"""Add the organizer-supplied canonical Juz ranges and verified portions.

Default: preview only. Commit uses insert-only semantics; conflicting existing
records block the migration and no assignment/history collection is written.
"""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import certifi
from bson import ObjectId
from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient
from pymongo.errors import PyMongoError

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "import_data" / "juz_reading_templates.json"
RANGE_FIELDS = ("startSurah", "startAyah", "endSurah", "endAyah")
BASELINE_ASSIGNED = set(range(1, 17)) | set(range(22, 31))


def canonical(doc):
    return {k: v for k, v in doc.items() if k not in {"_id", "createdAt"}}


def build_docs(source, surah_names, members, legacy_templates):
    by_key = {m.get("importKey"): m for m in members if m.get("importKey")}
    legacy_by_juz = {}
    for t in legacy_templates:
        legacy_by_juz.setdefault(t.get("juz"), []).append(t)
    parents, portions = [], []
    for entry in source["juz"]:
        juz = entry["juz"]
        parent = {"templateKey": f"canonical-juz:{juz}", "juz": juz,
                  "startSurah": entry["startSurah"], "startSurahName": surah_names[entry["startSurah"]-1],
                  "startAyah": entry["startAyah"], "endSurah": entry["endSurah"],
                  "endSurahName": surah_names[entry["endSurah"]-1], "endAyah": entry["endAyah"],
                  "baselineAssigned": juz in BASELINE_ASSIGNED,
                  "baselineDate": datetime(2026,11,18,tzinfo=timezone.utc),
                  "sourceVersion": source["version"], "sourceNote": source["sourceNote"]}
        parents.append(parent)
        part_entries = entry.get("portions")
        if not part_entries:
            legacy = sorted(legacy_by_juz.get(juz, []), key=lambda t: t.get("sourceRow", ""))
            source_member = legacy[0].get("memberId") if legacy else None
            source_row = legacy[0].get("sourceRow") if legacy else None
            part_entries = [{"portionIndex":1, "startSurah":entry["startSurah"], "startAyah":entry["startAyah"],
                             "endSurah":entry["endSurah"], "endAyah":entry["endAyah"],
                             "sourceMemberId":source_member, "sourceRow":source_row,
                             "label":f"Juz {juz} complete reading"}]
        for part in part_entries:
            source_member = by_key.get(part.get("sourceMemberKey"), {}).get("_id", part.get("sourceMemberId"))
            portions.append({"portionKey": f"{source['version']}:juz:{juz}:portion:{part['portionIndex']}",
                "juz":juz, "portionIndex":part["portionIndex"], "label":part.get("label", f"Portion {part['portionIndex']}"),
                "startSurah":part["startSurah"], "startSurahName":surah_names[part["startSurah"]-1],
                "startAyah":part["startAyah"], "endSurah":part["endSurah"],
                "endSurahName":surah_names[part["endSurah"]-1], "endAyah":part["endAyah"],
                "sourceMemberId":source_member, "sourceRow":part.get("sourceRow"),
                "sourceVersion":source["version"]})
    return parents, portions


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true")
    args=parser.parse_args()
    load_dotenv(ROOT / ".env")
    uri=os.getenv("MONGODB_URI")
    if not uri: raise SystemExit("MONGODB_URI is required.")
    os.environ.setdefault("ENABLE_DAILY_REVIEW_SCHEDULER", "false")
    import app
    client=MongoClient(uri,serverSelectionTimeoutMS=7000,tlsCAFile=certifi.where())
    try:
        db=client["quran_dashboard"]
        client.admin.command("ping")
        parents,portions=build_docs(json.loads(SOURCE.read_text()),app.SURAH_NAMES,
            list(db.members.find({}, {"importKey":1})),list(db.scheduleTemplates.find({"templateDate":app.parse_day("2026-11-18")})))
        db.juzTemplates.create_index([("juz",ASCENDING)],unique=True)
        db.readingPortions.create_index([("portionKey",ASCENDING)],unique=True)
        db.readingPortions.create_index([("juz",ASCENDING),("portionIndex",ASCENDING)],unique=True)
        conflicts=[]; to_insert_parents=[]; to_insert_portions=[]
        for doc in parents:
            old=db.juzTemplates.find_one({"juz":doc["juz"]})
            if old:
                if canonical(old)==canonical(doc): continue
                conflicts.append(f"Juz {doc['juz']} template differs from supplied version.")
            else: to_insert_parents.append(doc)
        for doc in portions:
            old=db.readingPortions.find_one({"portionKey":doc["portionKey"]})
            if old:
                if canonical(old)==canonical(doc): continue
                conflicts.append(f"Portion {doc['portionKey']} differs from supplied version.")
            else: to_insert_portions.append(doc)
        print(json.dumps({"database":"quran_dashboard","sourceVersion":"user-supplied-2026-11-27",
          "juzTemplatesTotal":len(parents),"juzTemplatesToInsert":len(to_insert_parents),
          "readingPortionsTotal":len(portions),"readingPortionsToInsert":len(to_insert_portions),
          "juz6Portions":2,"baselineOmittedJuz":[17,18,19,20,21],"conflicts":conflicts},indent=2))
        if not args.commit: return
        if conflicts: raise SystemExit("Conflicts found; no records were inserted.")
        now=datetime.now(timezone.utc)
        if to_insert_parents: db.juzTemplates.insert_many([{**d,"createdAt":now} for d in to_insert_parents],ordered=True)
        if to_insert_portions: db.readingPortions.insert_many([{**d,"createdAt":now} for d in to_insert_portions],ordered=True)
        print("Inserted missing Juz templates and reading portions. Existing records were not modified.")
    except PyMongoError as exc:
        raise SystemExit(f"MongoDB migration failed without modifying historical assignments: {exc}")
    finally: client.close()

if __name__=="__main__": main()
