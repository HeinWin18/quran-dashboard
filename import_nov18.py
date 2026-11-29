"""Reviewable, backup-first importer for the Rancho Masjid Nov. 18, 2026 roster.

Run without --commit to generate a review report. Commit requires that exact
report, a second fresh validation, a backup, and interactive confirmation.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime, time, timezone
from pathlib import Path

import certifi
from bson import ObjectId, json_util
from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

ROOT = Path(__file__).resolve().parent
DEFAULT_MANIFEST = ROOT / "import_data" / "november_18_2026_roster.json"
DEFAULT_REPORT = ROOT / "import_previews" / "november_18_2026_preview.json"
ROTATION_DAYS = {
    date(2026, 11, 14): 29,
    date(2026, 11, 15): 30,
    date(2026, 11, 16): 1,
    date(2026, 11, 17): 2,
    date(2026, 11, 18): 3,
}
TARGET_DATE = date(2026, 11, 18)
RANGE_FIELDS = ("startSurah", "startAyah", "endSurah", "endAyah")


def canonical_name(name):
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return "".join(ch for ch in normalized if ch.isalnum())


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read_manifest(path):
    raw = path.read_bytes()
    manifest = json.loads(raw)
    return manifest, digest(raw.decode("utf-8"))


def validate_manifest(manifest):
    errors, warnings = [], []
    if manifest.get("date") != TARGET_DATE.isoformat():
        errors.append("Manifest date must be 2026-11-18.")
    if not manifest.get("source"):
        errors.append("Source screenshot path/provenance is not recorded.")
    elif not Path(manifest["source"]).is_file():
        errors.append("Source screenshot is not available at the recorded path.")
    if manifest.get("sourceComplete") is False:
        errors.append("Source screenshot is cropped; the visible roster cannot be committed as a complete import.")
    if manifest.get("sourceSha256") and Path(manifest.get("source", "")).is_file():
        actual_sha = hashlib.sha256(Path(manifest["source"]).read_bytes()).hexdigest()
        if actual_sha != manifest["sourceSha256"]:
            errors.append("Source screenshot hash differs from the reviewed file.")
    rows = manifest.get("members")
    if not isinstance(rows, list) or not rows:
        errors.append("No roster members are transcribed; do not commit an empty import.")
        return errors, warnings
    if len(rows) != 26:
        errors.append(f"Source requires 26 individual member records; manifest has {len(rows)}.")

    seen = set()
    for i, row in enumerate(rows, start=1):
        raw_name = row.get("name") if isinstance(row, dict) else None
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not name:
            errors.append(f"Roster item {i} has no member name.")
            continue
        key = str(row.get("key") or canonical_name(name))
        if key in seen:
            errors.append(f"Duplicate member key in manifest: {key}.")
        seen.add(key)
        juz = row.get("juz")
        if isinstance(juz, bool) or not isinstance(juz, int) or not 1 <= juz <= 30:
            errors.append(f"{name}: Juz must be a whole number from 1 to 30.")
        portion = row.get("range")
        if portion is None:
            warnings.append(f"{name}: source has no transcribed Surah/Ayah range; values will remain null.")
            continue
        if not isinstance(portion, dict):
            errors.append(f"{name}: range must be an object or null.")
            continue
        values = {key: portion.get(key) for key in RANGE_FIELDS}
        missing = [key for key, value in values.items() if value is None or value == ""]
        if missing:
            warnings.append(f"{name}: incomplete source range; missing {', '.join(missing)} will remain null.")
        parsed = {}
        for key, value in values.items():
            if value is None or value == "":
                parsed[key] = None
                continue
            if isinstance(value, bool) or not str(value).isdigit():
                errors.append(f"{name}: {key} must be a whole-number source value.")
                continue
            parsed[key] = int(value)
        for key in ("startSurah", "endSurah"):
            if parsed.get(key) is not None and not 1 <= parsed[key] <= 114:
                errors.append(f"{name}: {key} must be between 1 and 114.")
        for key in ("startAyah", "endAyah"):
            if parsed.get(key) is not None and not 1 <= parsed[key] <= 286:
                errors.append(f"{name}: {key} must be between 1 and 286.")
        if not missing:
            if all(parsed.get(key) is not None for key in RANGE_FIELDS):
                if (parsed["endSurah"], parsed["endAyah"]) < (parsed["startSurah"], parsed["startAyah"]):
                    errors.append(f"{name}: range end precedes its start; check source transcription.")
    if not manifest.get("ambiguities"):
        warnings.append("No source ambiguities are documented. Confirm the missing Juz 17 and both Juz 6 entries from the screenshot.")
    juz6 = [row for row in rows if isinstance(row, dict) and row.get("juz") == 6]
    if len(juz6) != 2:
        errors.append(f"Expected two separate Juz 6 member records; manifest has {len(juz6)}.")
    elif canonical_name(juz6[0].get("name", "")) == canonical_name(juz6[1].get("name", "")):
        errors.append("The two Juz 6 portions must belong to two distinct members.")
    elif range_doc(juz6[0]) == range_doc(juz6[1]):
        errors.append("The two Juz 6 members must retain their separate reading portions.")
    if any(isinstance(row, dict) and row.get("juz") == 17 for row in rows):
        errors.append("Juz 17 is absent from the supplied schedule; remove any inferred Juz 17 assignment.")
    return errors, warnings


def range_doc(row):
    portion = row.get("range") if isinstance(row.get("range"), dict) else {}
    result = {}
    for key in RANGE_FIELDS:
        value = portion.get(key)
        result[key] = int(value) if value not in (None, "") and str(value).isdigit() else None
    return result


def date_doc(day):
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def rotated_juz(base_juz, day_offset):
    return ((base_juz - 1 + day_offset) % 30) + 1


def same_assignment(existing, wanted):
    keys = ("memberId", "date", "juz", *RANGE_FIELDS)
    return all(normalize_value(existing.get(key)) == normalize_value(wanted.get(key)) for key in keys)


def normalize_value(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return value


def load_database():
    uri = os.getenv("MONGODB_URI")
    if not uri:
        raise RuntimeError("MONGODB_URI is not set.")
    client = MongoClient(uri, serverSelectionTimeoutMS=7000, tlsCAFile=certifi.where())
    client.admin.command("ping")
    db = client["quran_dashboard"]
    members, assignments = db.members, db.assignments
    templates = db.scheduleTemplates
    return client, db, members, assignments, templates


def ensure_indexes(members, assignments, templates):
    members.create_index([("importKey", ASCENDING)], unique=True, sparse=True)
    templates.create_index([("templateKey", ASCENDING)], unique=True)
    assignments.create_index([("memberId", ASCENDING), ("date", ASCENDING)], unique=True)


def prepare_plan(manifest, members, assignments, templates):
    errors, warnings = validate_manifest(manifest)
    plan_rows, rotations = [], []
    source_tag = "rancho-quran-2026-11-18"
    for row in manifest.get("members", []):
        if not isinstance(row, dict):
            continue
        raw_name = row.get("name")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        if not name:
            continue
        key = str(row.get("key") or canonical_name(name))
        normalized = canonical_name(name)
        matches = [m for m in members.find({}, {"name": 1, "active": 1}) if canonical_name(m.get("name", "")) == normalized]
        if len(matches) > 1:
            errors.append(f"{name}: matches {len(matches)} existing member records; resolve identity before commit.")
            continue
        if matches and not matches[0].get("active", False):
            errors.append(f"{name}: matching member is inactive; importer will not silently reactivate them.")
            continue
        member = matches[0] if matches else None
        member_id = member["_id"] if member else None
        member_action = "reuse" if member else "insert"
        if member is None:
            keyed = members.find_one({"importKey": key})
            if keyed:
                member, member_id, member_action = keyed, keyed["_id"], "reuse"
        portion = range_doc(row)
        template_key = f"{source_tag}:{key}"
        template_wanted = {"templateKey": template_key, "sourceTag": source_tag, "memberKey": key,
                           "memberId": member_id, "templateDate": date_doc(TARGET_DATE), "juz": row.get("juz"),
                           **portion, "sourceRow": row.get("sourceRow")}
        old_template = templates.find_one({"templateKey": template_key})
        if old_template:
            compare_keys = ("sourceTag", "memberKey", "templateDate", "juz", *RANGE_FIELDS, "sourceRow")
            if all(normalize_value(old_template.get(k)) == normalize_value(template_wanted.get(k)) for k in compare_keys):
                template_action = "skip-identical"
            else:
                errors.append(f"{name}: existing schedule template differs; it will not be overwritten.")
                template_action = "conflict"
        else:
            template_action = "insert"

        assignment_wanted = {"memberId": member_id, "date": date_doc(TARGET_DATE), "juz": row.get("juz"),
                             **portion, "status": "pending", "completedAt": None,
                             "sourceImportKey": template_key, "sourceRow": row.get("sourceRow"),
                             "createdAt": datetime.now(timezone.utc)}
        old_assignment = assignments.find_one({"memberId": member_id, "date": date_doc(TARGET_DATE)}) if member_id else None
        if old_assignment:
            if same_assignment(old_assignment, assignment_wanted):
                assignment_action = "skip-identical"
            else:
                errors.append(f"{name}: Nov. 18 assignment already exists with different values; it will not be overwritten.")
                assignment_action = "conflict"
        else:
            assignment_action = "insert"

        if member_id and isinstance(row.get("juz"), int):
            history = list(assignments.find({"memberId": member_id,
                "date": {"$gte": date_doc(date(2026, 11, 14)), "$lte": date_doc(TARGET_DATE)}}).sort("date", ASCENDING))
            hist_by_date = {item["date"].date(): item for item in history}
            per_day = {}
            for historic_day in ROTATION_DAYS:
                offset = (historic_day - TARGET_DATE).days
                expected = rotated_juz(row["juz"], offset)
                current = hist_by_date.get(historic_day)
                actual = current.get("juz") if current else (row["juz"] if historic_day == TARGET_DATE else None)
                per_day[historic_day.isoformat()] = {"expectedJuz": expected, "actualJuz": actual,
                    "source": "database" if current else ("manifest" if historic_day == TARGET_DATE else "missing")}
                if normalized == "junaid" and expected != ROTATION_DAYS[historic_day]:
                    errors.append(f"Junaid: rotation rule calculation disagrees with confirmed history for {historic_day.isoformat()}.")
                if actual is not None and actual != expected:
                    errors.append(f"{name}: rotation mismatch on {historic_day.isoformat()} (expected Juz {expected}, found Juz {actual}).")
            if normalized == "junaid":
                missing_days = [d for d, v in per_day.items() if v["actualJuz"] is None]
                rotations.append({"member": name, "dates": per_day, "missingDates": missing_days})
                if missing_days:
                    warnings.append(f"Junaid: rotation history is missing {', '.join(missing_days)}; those days cannot be validated against MongoDB.")
            else:
                rotations.append({"member": name, "dates": per_day})
        plan_rows.append({"name": name, "memberKey": key, "memberAction": member_action,
                          "memberId": str(member_id) if member_id else None,
                          "sourceRow": row.get("sourceRow"), "juz": row.get("juz"),
                          **portion, "templateAction": template_action,
                          "assignmentAction": assignment_action,
                          "template": template_wanted, "assignment": assignment_wanted,
                          "newMember": member is None})

    junaid = next((r for r in plan_rows if canonical_name(r["name"]) == "junaid"), None)
    if not junaid:
        errors.append("Junaid is missing from the manifest; the required Nov. 14–18 rotation check cannot be run.")
    elif junaid.get("juz") != 3:
        errors.append(f"Junaid must be assigned Juz 3 on Nov. 18; manifest has Juz {junaid.get('juz')}.")
    report = {"date": TARGET_DATE.isoformat(), "source": manifest.get("source"),
              "sourceIssues": manifest.get("ambiguities", []),
              "rotationRule": "Every member advances one Juz per calendar day; 30 wraps to 1.",
              "rotationValidation": rotations, "rows": [
                  {key: value for key, value in row.items() if key not in ("template", "assignment", "newMember")}
                  for row in plan_rows], "errors": errors, "warnings": warnings,
              "counts": {"rosterRows": len(plan_rows), "newMembers": sum(r["newMember"] for r in plan_rows),
                         "templatesToInsert": sum(r["templateAction"] == "insert" for r in plan_rows),
                         "assignmentsToInsert": sum(r["assignmentAction"] == "insert" for r in plan_rows)}}
    plan_bytes = json.dumps(report, sort_keys=True, default=str, ensure_ascii=False)
    return report, plan_rows, errors, digest(plan_bytes)


def write_report(path, report, manifest_hash, plan_hash):
    path.parent.mkdir(parents=True, exist_ok=True)
    result = {**report, "manifestSha256": manifest_hash, "planSha256": plan_hash,
              "generatedAt": datetime.now(timezone.utc).isoformat()}
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    return result


def backup_database(db):
    backup_dir = ROOT / "import_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(backup_dir, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"quran_dashboard_before_nov18_import_{stamp}.extended.json"
    snapshot = {name: list(db[name].find({}) ) for name in ("members", "assignments", "scheduleTemplates")}
    path.write_text(json_util.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def commit_plan(client, db, members, assignments, templates, rows, backup_path):
    # Atlas supports transactions; fail closed if atomic commit is unavailable.
    with client.start_session() as session:
        with session.start_transaction():
            for row in rows:
                if row["memberAction"] == "insert":
                    result = members.insert_one({"name": row["name"], "active": True,
                        "importKey": row["memberKey"], "createdAt": datetime.now(timezone.utc)}, session=session)
                    row["memberId"] = result.inserted_id
                    row["template"]["memberId"] = result.inserted_id
                    row["assignment"]["memberId"] = result.inserted_id
                elif row["memberId"]:
                    row["memberId"] = ObjectId(row["memberId"])
                    row["template"]["memberId"] = row["memberId"]
                    row["assignment"]["memberId"] = row["memberId"]
                if row["templateAction"] == "insert":
                    templates.insert_one(row["template"], session=session)
                if row["assignmentAction"] == "insert":
                    assignments.insert_one(row["assignment"], session=session)
    return {"committed": True, "backup": str(backup_path),
            "membersInserted": sum(r["memberAction"] == "insert" for r in rows),
            "templatesInserted": sum(r["templateAction"] == "insert" for r in rows),
            "assignmentsInserted": sum(r["assignmentAction"] == "insert" for r in rows)}


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--commit", action="store_true", help="Commit only after reviewing a generated report.")
    parser.add_argument("--review", type=Path, help="Exact preview report produced before commit.")
    args = parser.parse_args()
    if not args.manifest.exists():
        parser.error(f"Manifest not found: {args.manifest}")
    manifest, manifest_hash = read_manifest(args.manifest)
    client = None
    try:
        client, db, members, assignments, templates = load_database()
        report, rows, errors, plan_hash = prepare_plan(manifest, members, assignments, templates)
        if not args.commit:
            result = write_report(args.report, report, manifest_hash, plan_hash)
            print(json.dumps({"preview": str(args.report), "errors": len(errors), **result["counts"]}, indent=2))
            print("Review the JSON report. Nothing was written to MongoDB.")
            return 0 if not errors else 2

        if not args.review or not args.review.exists():
            print("Commit blocked: pass --review with the preview report you reviewed.", file=sys.stderr)
            return 2
        reviewed = json.loads(args.review.read_text(encoding="utf-8"))
        if reviewed.get("manifestSha256") != manifest_hash or reviewed.get("planSha256") != plan_hash:
            print("Commit blocked: source or database plan changed since preview; generate and review a new preview.", file=sys.stderr)
            return 2
        if errors:
            print("Commit blocked: validation report contains errors.", file=sys.stderr)
            return 2
        print(f"Plan: {report['counts']}")
        print(f"Junaid rotation: {json.dumps(next((x for x in report['rotationValidation'] if canonical_name(x['member']) == 'junaid'), {}), ensure_ascii=False)}")
        confirmation = input("Type IMPORT NOVEMBER 18 to commit after review: ").strip()
        if confirmation != "IMPORT NOVEMBER 18":
            print("Cancelled; no changes made.")
            return 1
        backup_path = backup_database(db)
        ensure_indexes(members, assignments, templates)
        result = commit_plan(client, db, members, assignments, templates, rows, backup_path)
        print(json.dumps(result, indent=2))
        return 0
    except (RuntimeError, PyMongoError, DuplicateKeyError) as exc:
        print(f"Import stopped safely: {exc}", file=sys.stderr)
        return 2
    finally:
        if client:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
