import os
import secrets
import re
import unicodedata
import threading
import time as time_module
from datetime import timedelta
from zoneinfo import ZoneInfo
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile
from xml.sax.saxutils import escape as xml_escape
from hmac import compare_digest
from datetime import date, datetime, time, timezone
from functools import wraps
from urllib.parse import quote, urlsplit

import certifi
import requests
from bson import ObjectId
from dotenv import load_dotenv
from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, session, url_for
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import check_password_hash, generate_password_hash
from itsdangerous import BadSignature, URLSafeSerializer

load_dotenv()
app = Flask(__name__)
configured_public_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY", "change-this-before-deploying"),
    PUBLIC_BASE_URL=configured_public_base,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",
)
if configured_public_base:
    parsed_public_base = urlsplit(configured_public_base)
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if not parsed_public_base.netloc or parsed_public_base.username or parsed_public_base.password or parsed_public_base.path not in ("", "/") or parsed_public_base.query or parsed_public_base.fragment:
        raise RuntimeError("PUBLIC_BASE_URL must be an origin only, such as https://quran.example.org.")
    if parsed_public_base.scheme != "https" and not (parsed_public_base.scheme == "http" and parsed_public_base.hostname in local_hosts):
        raise RuntimeError("PUBLIC_BASE_URL must use HTTPS outside local development.")
elif app.config["SESSION_COOKIE_SECURE"]:
    raise RuntimeError("Set PUBLIC_BASE_URL to the public HTTPS origin when COOKIE_SECURE=true.")
REPORTING_TIMEZONE = ZoneInfo(os.getenv("REPORTING_TIMEZONE", "America/Los_Angeles"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "basem")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
ADMIN_PASSWORD_HASH = generate_password_hash(ADMIN_PASSWORD) if ADMIN_PASSWORD else None

# Quran surah numbers are the stored values; labels are rendered from this stable
# canonical list so each historical range stays explicit and reproducible.
SURAH_NAMES = [
    "Al-Fatihah", "Al-Baqarah", "Aal-E-Imran", "An-Nisa", "Al-Ma'idah", "Al-An'am", "Al-A'raf", "Al-Anfal", "At-Tawbah", "Yunus",
    "Hud", "Yusuf", "Ar-Ra'd", "Ibrahim", "Al-Hijr", "An-Nahl", "Al-Isra", "Al-Kahf", "Maryam", "Ta-Ha",
    "Al-Anbya", "Al-Hajj", "Al-Mu'minun", "An-Nur", "Al-Furqan", "Ash-Shu'ara", "An-Naml", "Al-Qasas", "Al-Ankabut", "Ar-Rum",
    "Luqman", "As-Sajdah", "Al-Ahzab", "Saba", "Fatir", "Ya-Sin", "As-Saffat", "Sad", "Az-Zumar", "Ghafir",
    "Fussilat", "Ash-Shura", "Az-Zukhruf", "Ad-Dukhan", "Al-Jathiyah", "Al-Ahqaf", "Muhammad", "Al-Fath", "Al-Hujurat", "Qaf",
    "Adh-Dhariyat", "At-Tur", "An-Najm", "Al-Qamar", "Ar-Rahman", "Al-Waqi'ah", "Al-Hadid", "Al-Mujadila", "Al-Hashr", "Al-Mumtahanah",
    "As-Saff", "Al-Jumu'ah", "Al-Munafiqun", "At-Taghabun", "At-Talaq", "At-Tahrim", "Al-Mulk", "Al-Qalam", "Al-Haqqah", "Al-Ma'arij",
    "Nuh", "Al-Jinn", "Al-Muzzammil", "Al-Muddaththir", "Al-Qiyamah", "Al-Insan", "Al-Mursalat", "An-Naba", "An-Nazi'at", "Abasa",
    "At-Takwir", "Al-Infitar", "Al-Mutaffifin", "Al-Inshiqaq", "Al-Buruj", "At-Tariq", "Al-A'la", "Al-Ghashiyah", "Al-Fajr", "Al-Balad",
    "Ash-Shams", "Al-Layl", "Ad-Duha", "Ash-Sharh", "At-Tin", "Al-Alaq", "Al-Qadr", "Al-Bayyinah", "Az-Zalzalah", "Al-Adiyat",
    "Al-Qari'ah", "At-Takathur", "Al-Asr", "Al-Humazah", "Al-Fil", "Quraysh", "Al-Ma'un", "Al-Kawthar", "Al-Kafirun", "An-Nasr",
    "Al-Masad", "Al-Ikhlas", "Al-Falaq", "An-Nas",
]

client = None
members = assignments = schedule_templates = calendar_runs = None
juz_templates = reading_portions = reminders = None
try:
    mongo_uri = os.getenv("MONGODB_URI")
    if mongo_uri:
        client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000, tlsCAFile=certifi.where())
        db = client["quran_dashboard"]
        members, assignments = db.members, db.assignments
        schedule_templates, calendar_runs = db.scheduleTemplates, db.calendarRuns
        juz_templates, reading_portions, reminders = db.juzTemplates, db.readingPortions, db.reminders
        members.create_index([("active", ASCENDING), ("name", ASCENDING)])
        assignments.create_index([("memberId", ASCENDING), ("date", ASCENDING)], unique=True)
        assignments.create_index([("date", ASCENDING), ("status", ASCENDING)])
        assignments.create_index([("date", ASCENDING), ("slotNumber", ASCENDING)])
        schedule_templates.create_index([("templateKey", ASCENDING)], unique=True)
        calendar_runs.create_index([("date", ASCENDING)], unique=True)
        juz_templates.create_index([("juz", ASCENDING)], unique=True)
        reading_portions.create_index([("portionKey", ASCENDING)], unique=True)
        reading_portions.create_index([("juz", ASCENDING), ("portionIndex", ASCENDING)], unique=True)
        reminders.create_index([("assignmentId", ASCENDING)], unique=True)
        reminders.create_index([("status", ASCENDING), ("preparedAt", ASCENDING)])
except PyMongoError:
    app.logger.exception("Could not initialize MongoDB")


def api_error(message, status=400):
    return jsonify(error=message), status


def public_url(endpoint, **values):
    """Use the configured public origin for shareable links when available."""
    path = url_for(endpoint, **values)
    base = app.config.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    return f"{base}{path}" if base else url_for(endpoint, _external=True, **values)


def request_json_object():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else None


def mongo_ready():
    if any(value is None for value in (members, assignments, schedule_templates, calendar_runs, juz_templates, reading_portions, reminders)):
        return False
    try:
        client.admin.command("ping")
        return True
    except PyMongoError:
        return False


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("authenticated"):
            if request.path.startswith("/api/"):
                return api_error("Please log in to continue.", 401)
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


def parse_day(value):
    try:
        return datetime.combine(date.fromisoformat(value), time.min, tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise ValueError("Date must use YYYY-MM-DD format.")


def serialize(doc):
    doc["id"] = str(doc.pop("_id"))
    doc.pop("completionLinkNonce", None)
    if isinstance(doc.get("memberId"), ObjectId):
        doc["memberId"] = str(doc["memberId"])
    for key in ("date", "completedAt", "createdAt"):
        if isinstance(doc.get(key), datetime):
            doc[key] = doc[key].astimezone(timezone.utc).isoformat()
    for field in ("startSurah", "endSurah"):
        number = doc.get(field)
        if isinstance(number, int) and 1 <= number <= len(SURAH_NAMES):
            doc[field + "Name"] = SURAH_NAMES[number - 1]
    return doc


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.before_request
def csrf_guard():
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    expected = session.get("csrf_token", "")
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    if expected and supplied and compare_digest(expected, supplied):
        return None
    if request.path.startswith("/api/"):
        return api_error("Your request could not be verified. Refresh the page and try again.", 400)
    return "Your request could not be verified. Refresh the page and try again.", 400


def parse_assignment_range(data):
    """Validate explicit range endpoints without inferring anything from Juz."""
    required = ("startSurah", "startAyah", "endSurah", "endAyah")
    missing = [key for key in required if key not in data or data[key] in (None, "")]
    if missing:
        raise ValueError("Enter both Surah and Ayah endpoints for the reading range.")
    try:
        parsed = []
        for key in required:
            value = data[key]
            if isinstance(value, bool) or not str(value).isdigit():
                raise ValueError
            parsed.append(int(value))
        start_surah, start_ayah, end_surah, end_ayah = parsed
    except (TypeError, ValueError):
        raise ValueError("Surah and Ayah values must be whole numbers.")
    if not 1 <= start_surah <= len(SURAH_NAMES) or not 1 <= end_surah <= len(SURAH_NAMES):
        raise ValueError("Surah numbers must be between 1 and 114.")
    if not 1 <= start_ayah <= 286 or not 1 <= end_ayah <= 286:
        raise ValueError("Ayah numbers must be between 1 and 286.")
    if (end_surah, end_ayah) < (start_surah, start_ayah):
        raise ValueError("The end of the reading range must come after its start.")
    return {
        "startSurah": start_surah,
        "startAyah": start_ayah,
        "endSurah": end_surah,
        "endAyah": end_ayah,
    }


BASELINE_DATE = date(2026, 11, 18)
RANGE_FIELDS = ("startSurah", "startAyah", "endSurah", "endAyah")


def rotate_juz(base_juz, day_offset):
    if isinstance(base_juz, bool) or not isinstance(base_juz, int) or not 1 <= base_juz <= 30:
        raise ValueError("Juz must be between 1 and 30.")
    return ((base_juz - 1 + day_offset) % 30) + 1


def source_slot(source_row):
    match = re.fullmatch(r"\s*(\d+)([A-Za-z]?)\s*", str(source_row or ""))
    if not match:
        return 999, ""
    return int(match.group(1)), match.group(2).upper()


def has_range(template):
    return all(isinstance(template.get(key), int) and not isinstance(template.get(key), bool)
               for key in ("startSurah", "startAyah", "endSurah", "endAyah"))


def build_generation_plan(templates, active_member_ids, target_date):
    """Plan a date from the Nov. 18 baseline; missing portions remain null."""
    offset = (target_date - BASELINE_DATE).days
    baseline = [template for template in templates if template.get("memberId") in active_member_ids]
    inactive_count = len(templates) - len(baseline)
    warnings = []
    if inactive_count:
        warnings.append(f"Skipped {inactive_count} baseline member(s) who are currently inactive.")
    untemplated_count = len(active_member_ids - {template.get("memberId") for template in baseline})
    if untemplated_count:
        warnings.append(f"Skipped {untemplated_count} active member(s) without a verified November 18 baseline assignment.")

    recipient_groups, source_groups = {}, {}
    for template in baseline:
        target_juz = rotate_juz(template["juz"], offset)
        recipient_groups.setdefault(target_juz, []).append(template)
    for template in templates:
        if has_range(template):
            source_groups.setdefault(template["juz"], []).append(template)
    for group in recipient_groups.values():
        group.sort(key=lambda item: source_slot(item.get("sourceRow")))
    for group in source_groups.values():
        group.sort(key=lambda item: source_slot(item.get("sourceRow")))

    plan = []
    for target_juz, recipients in recipient_groups.items():
        candidates = source_groups.get(target_juz, [])
        matched = len(candidates) == len(recipients) and bool(candidates)
        reason = None
        if not candidates:
            reason = f"No verified reading template exists for Juz {target_juz}."
        elif len(candidates) != len(recipients):
            reason = (f"Juz {target_juz} needs {len(recipients)} separate reading portion(s), "
                      f"but the Nov. 18 source has {len(candidates)}.")
        if reason:
            warnings.append(reason)
        for index, recipient in enumerate(recipients):
            portion = candidates[index] if matched else None
            slot_number, slot_part = source_slot(recipient.get("sourceRow"))
            plan.append({
                "memberId": recipient["memberId"],
                "date": datetime.combine(target_date, time.min, tzinfo=timezone.utc),
                "juz": target_juz,
                "startSurah": portion.get("startSurah") if portion else None,
                "startAyah": portion.get("startAyah") if portion else None,
                "endSurah": portion.get("endSurah") if portion else None,
                "endAyah": portion.get("endAyah") if portion else None,
                "status": "pending", "completedAt": None, "reportedVia": None,
                "slotNumber": slot_number, "slotPart": slot_part,
                "sourceRow": recipient.get("sourceRow"),
                "sourceTemplateId": str(portion["_id"]) if portion else None,
                "templateStatus": "available" if portion else "missing",
                "templateMissingReason": reason,
                "createdAt": datetime.now(timezone.utc),
            })
    plan.sort(key=lambda item: (item["slotNumber"], item["slotPart"]))
    return plan, warnings


def build_portioned_generation_plan(member_templates, active_member_ids, target_date, juz_template_docs, portion_docs):
    """Generate member assignments using explicit Juz -> portion references.

    Every member assigned a Juz references that Juz's verified portions. A Juz
    may have multiple portions for one member, or one portion shared by members.
    Portion endpoints are stored once in readingPortions, never copied here.
    """
    offset = (target_date - BASELINE_DATE).days
    parents = {doc["juz"]: doc for doc in juz_template_docs}
    portions_by_juz = {}
    for portion in portion_docs:
        portions_by_juz.setdefault(portion["juz"], []).append(portion)
    for portions in portions_by_juz.values():
        portions.sort(key=lambda p: p["portionIndex"])
    baseline = [t for t in member_templates if t.get("memberId") in active_member_ids]
    warnings = []
    missing_members = len(active_member_ids - {t.get("memberId") for t in baseline})
    if missing_members:
        warnings.append(f"Skipped {missing_members} active member(s) without a Nov. 18 baseline assignment.")
    # A repeated Juz may share one portion only when that portion is the
    # complete verified Juz range. Multiple verified portions remain attached
    # individually to the corresponding member assignments.
    recipients_by_juz = {}
    for source in baseline:
        recipients_by_juz.setdefault(rotate_juz(source["juz"], offset), []).append(source)
    blocked_juz = set()
    for target_juz, recipients in recipients_by_juz.items():
        portions = portions_by_juz.get(target_juz, [])
        if len(recipients) > 1 and len(portions) == 1:
            parent = parents.get(target_juz)
            portion = portions[0]
            complete_range = bool(parent) and all(parent.get(field) == portion.get(field) for field in RANGE_FIELDS)
            if complete_range:
                continue
            blocked_juz.add(target_juz)
            warnings.append(
                f"Juz {target_juz} is assigned to {len(recipients)} members but has one complete reading portion; "
                "confirm whether they share it or provide verified separate ranges before generating this date."
            )

    plan = []
    for source in baseline:
        target_juz = rotate_juz(source["juz"], offset)
        if target_juz in blocked_juz:
            continue
        parent = parents.get(target_juz)
        portions = portions_by_juz.get(target_juz, [])
        if not parent or not portions:
            warnings.append(f"Juz {target_juz} has no verified Juz/portion template; no assignment was created for {source.get('memberKey', 'a member')}.")
            continue
        slot_number, slot_part = source_slot(source.get("sourceRow"))
        plan.append({
            "memberId": source["memberId"],
            "date": datetime.combine(target_date, time.min, tzinfo=timezone.utc),
            "juz": target_juz,
            "juzTemplateId": parent["_id"],
            "readingPortionIds": [portion["_id"] for portion in portions],
            "status": "pending", "completedAt": None, "reportedVia": None,
            "slotNumber": slot_number, "slotPart": slot_part,
            "sourceRow": source.get("sourceRow"),
            "templateStatus": "available", "templateMissingReason": None,
            "createdAt": datetime.now(timezone.utc),
        })
    plan.sort(key=lambda item: (item["slotNumber"], item["slotPart"]))
    return plan, warnings


def assignment_deadline(assignment):
    raw = assignment.get("date")
    if isinstance(raw, datetime): assignment_day = raw.date()
    elif isinstance(raw, date): assignment_day = raw
    elif isinstance(raw, str): assignment_day = date.fromisoformat(raw[:10])
    else: raise ValueError("Assignment has no valid calendar date.")
    local_deadline = datetime.combine(assignment_day + timedelta(days=1), time(10, 0), tzinfo=REPORTING_TIMEZONE)
    return local_deadline.astimezone(timezone.utc)


def completion_change_for_assignment(status, assignment, now=None, reported_via="admin"):
    now = now or datetime.now(timezone.utc)
    deadline = assignment_deadline(assignment)
    if status == "completed":
        final_status = "completed_late" if now >= deadline else "completed"
        return {"status": final_status, "completedAt": now, "reportedVia": reported_via}
    if status == "pending":
        if now >= deadline:
            return {"status": "overdue", "completedAt": None, "reportedVia": None,
                    "overdueAt": assignment.get("overdueAt") or now}
        return {"status": "pending", "completedAt": None, "reportedVia": None, "overdueAt": None}
    raise ValueError("Status must be pending or completed.")


def shared_juz_assignments(item):
    """Return all member records for this date's shared Juz."""
    group = list(assignments.find({"date": item["date"], "juz": item["juz"]}))
    return group or [item]


def update_shared_juz_status(item, changes):
    group = shared_juz_assignments(item)
    ids = [row["_id"] for row in group]
    if client is None:
        result = assignments.update_many({"_id": {"$in": ids}}, {"$set": changes})
    else:
        with client.start_session() as mongo_session:
            with mongo_session.start_transaction():
                result = assignments.update_many({"_id": {"$in": ids}}, {"$set": changes}, session=mongo_session)
    return result, group


def count_status_juz(items, status):
    return len({(item.get("date"), item.get("juz")) for item in items if item.get("status") == status})


def issue_completion_token(assignment):
    nonce = assignment.get("completionLinkNonce")
    if not nonce:
        nonce = secrets.token_urlsafe(32)
        assignments.update_one({"_id": assignment["_id"], "completionLinkNonce": {"$exists": False}}, {"$set": {"completionLinkNonce": nonce}})
        assignment = assignments.find_one({"_id": assignment["_id"]})
        nonce = assignment.get("completionLinkNonce") or nonce
    serializer = URLSafeSerializer(app.config["SECRET_KEY"], salt="quran-dashboard-personal-completion-v1")
    return serializer.dumps({"assignmentId": str(assignment["_id"]), "memberId": str(assignment["memberId"]), "nonce": nonce})


def persist_daily_calendar(target):
    day = datetime.combine(target, time.min, tzinfo=timezone.utc)
    if calendar_already_exists(assignments.count_documents({"date": day}), calendar_runs.find_one({"date": day})):
        return {"created": False}
    templates = list(schedule_templates.find({"templateDate": datetime.combine(BASELINE_DATE, time.min, tzinfo=timezone.utc)}))
    canonical_juz = list(juz_templates.find({}))
    canonical_portions = list(reading_portions.find({}))
    active_ids = {m["_id"] for m in members.find({"active": True}, {"_id": 1})}
    plan, warnings = build_portioned_generation_plan(templates, active_ids, target, canonical_juz, canonical_portions)
    if not plan:
        return {"created": False, "error": "No active members have a verified November 18 baseline.", "status": 409}
    expected_assignments = sum(1 for template in templates if template.get("memberId") in active_ids)
    blocking_warnings = [warning for warning in warnings if not warning.startswith("Skipped ")]
    if blocking_warnings or len(plan) != expected_assignments:
        details = "\n".join(f"• {warning}" for warning in (blocking_warnings or warnings))
        return {"created": False,
                "error": "Calendar not generated because the verified schedule is incomplete or ambiguous." + ("\n" + details if details else ""),
                "status": 422}
    record = {"date": day, "generatedAt": datetime.now(timezone.utc), "assignmentCount": len(plan), "warnings": warnings}
    with client.start_session() as mongo_session:
        with mongo_session.start_transaction():
            assignments.insert_many(plan, session=mongo_session)
            calendar_runs.insert_one(record, session=mongo_session)
    return {"created": True, "date": target.isoformat(), "assignmentsCreated": len(plan),
            "assignmentSlots": len({p["slotNumber"] for p in plan}), "warnings": warnings}


def run_daily_review(now=None):
    """Review only the previous local calendar day's assignments, once due."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None: now = now.replace(tzinfo=timezone.utc)
    local_now = now.astimezone(REPORTING_TIMEZONE)
    if local_now.time().replace(tzinfo=None) < time(10, 0): return {"overdue": 0, "reminders": 0}
    previous_date = local_now.date() - timedelta(days=1)
    previous_start = datetime.combine(previous_date, time.min, tzinfo=timezone.utc)
    daily_query = {"date": previous_start}
    transitioned = 0
    for item in assignments.find({**daily_query, "status": "pending"}):
        if assignment_deadline(item) <= now:
            result = assignments.update_one({"_id": item["_id"], "status": "pending"}, {"$set": {"status": "overdue", "overdueAt": now}})
            transitioned += result.modified_count
    prepared = 0
    for item in assignments.find({**daily_query, "status": "overdue"}):
        if reminders.find_one({"assignmentId": item["_id"]}): continue
        nonce_token = issue_completion_token(item)
        member = members.find_one({"_id": item["memberId"]}) or {}
        reminder = {"assignmentId": item["_id"], "memberId": item["memberId"],
                    "assignmentDate": item["date"], "status": "prepared",
                    "preparationStatus": "prepared", "deliveryStatus": "not_sent", "sentAt": None,
                    "preparedAt": now,
                    "completionToken": nonce_token, "memberNameSnapshot": member.get("name", "Member"),
                    "copiedAt": None, "whatsappOpenedAt": None, "resolvedAt": None}
        result = reminders.update_one({"assignmentId": item["_id"]}, {"$setOnInsert": reminder}, upsert=True)
        prepared += int(result.upserted_id is not None)
    calendar_result = persist_daily_calendar(local_now.date())
    if calendar_result.get("error"):
        app.logger.warning("Daily calendar was not generated: %s", calendar_result["error"])
    return {"overdue": transitioned, "reminders": prepared,
            "calendarCreated": bool(calendar_result.get("created"))}


def start_daily_review_scheduler():
    if os.getenv("ENABLE_DAILY_REVIEW_SCHEDULER", "true").lower() != "true" or client is None:
        return
    def loop():
        while True:
            try:
                if mongo_ready(): run_daily_review()
            except Exception:
                app.logger.exception("Daily overdue review failed; next check will retry idempotently")
            time_module.sleep(60)
    thread = threading.Thread(target=loop, name="quran-daily-review", daemon=True)
    thread.start()


def assignment_portions(assignment):
    """Resolve portion references; legacy ranges remain supported unchanged."""
    ids = assignment.get("readingPortionIds") or []
    if ids and reading_portions is not None:
        docs = list(reading_portions.find({"_id": {"$in": ids}}))
        by_id = {doc["_id"]: doc for doc in docs}
        return [by_id[oid] for oid in ids if oid in by_id]
    if has_range(assignment):
        legacy = {key: assignment.get(key) for key in ("startSurah", "startAyah", "endSurah", "endAyah")}
        row = assignment.get("sourceRow", "")
        legacy.update({"portionIndex": 1, "label": "First Half" if str(row).endswith("A") else "Second Half" if str(row).endswith("B") else "Reading portion"})
        return [legacy]
    # Old generated assignments intentionally carried null endpoints when a
    # source-row count did not match the target Juz. The organizer has since
    # supplied verified templates for every Juz. Resolve those legacy rows at
    # read time only; do not rewrite or backfill the historical assignment.
    if assignment.get("templateStatus") == "missing" and assignment.get("templateMissingReason") and reading_portions is not None:
        return list(reading_portions.find({"juz": assignment.get("juz")}).sort("portionIndex", ASCENDING))
    return []


def public_assignment(assignment):
    item = dict(assignment)
    portion_list = assignment_portions(item)
    parent = (juz_templates.find_one({"_id": item["juzTemplateId"]}) if item.get("juzTemplateId") and juz_templates is not None
              else (juz_templates.find_one({"juz": item.get("juz")}) if juz_templates is not None else None))
    if parent:
        item["juzRange"] = {key: parent.get(key) for key in RANGE_FIELDS}
        item["juzRange"]["startSurahName"] = parent.get("startSurahName")
        item["juzRange"]["endSurahName"] = parent.get("endSurahName")
    item["readingPortions"] = []
    for portion in portion_list:
        public = {key: portion.get(key) for key in ("portionIndex", "label", "startSurah", "startAyah", "endSurah", "endAyah", "startSurahName", "endSurahName")}
        if isinstance(public.get("startSurah"), int) and 1 <= public["startSurah"] <= len(SURAH_NAMES): public["startSurahName"] = SURAH_NAMES[public["startSurah"]-1]
        if isinstance(public.get("endSurah"), int) and 1 <= public["endSurah"] <= len(SURAH_NAMES): public["endSurahName"] = SURAH_NAMES[public["endSurah"]-1]
        item["readingPortions"].append(public)
    if len(portion_list) == 1:
        for key in ("startSurah", "startAyah", "endSurah", "endAyah"):
            if not is_positive_int(item.get(key)):
                item[key] = portion_list[0].get(key)
    if "readingPortionIds" in item:
        item["readingPortionIds"] = [str(value) for value in item["readingPortionIds"]]
    if isinstance(item.get("juzTemplateId"), ObjectId): item["juzTemplateId"] = str(item["juzTemplateId"])
    return serialize(item)


def completion_change(status, reported_via, now=None):
    if status not in ("pending", "completed"):
        raise ValueError("Status must be pending or completed.")
    completed_at = (now or datetime.now(timezone.utc)) if status == "completed" else None
    return {"status": status, "completedAt": completed_at,
            "reportedVia": reported_via if status == "completed" else None}


def personal_token_matches(payload, assignment):
    if not payload or not assignment:
        return False
    return (str(assignment.get("_id")) == str(payload.get("assignmentId"))
            and str(assignment.get("memberId")) == str(payload.get("memberId"))
            and bool(assignment.get("completionLinkNonce"))
            and compare_digest(str(assignment["completionLinkNonce"]), str(payload.get("nonce", ""))))


def calendar_already_exists(assignments_for_date, run_for_date):
    return bool(assignments_for_date or run_for_date)


@app.get("/login")
def login():
    if session.get("authenticated"):
        return redirect(url_for("dashboard"))
    return render_template("login.html", csrf_token=csrf_token())


@app.post("/login")
def login_submit():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if ADMIN_PASSWORD_HASH and username == ADMIN_USERNAME and check_password_hash(ADMIN_PASSWORD_HASH, password):
        session.clear()
        session["authenticated"] = True
        session["username"] = username
        session["csrf_token"] = secrets.token_urlsafe(32)
        return redirect(url_for("dashboard"))
    return render_template("login.html", error="The username or password was incorrect.", csrf_token=csrf_token()), 401


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
@login_required
def dashboard():
    selected = request.args.get("date")
    try: selected = date.fromisoformat(selected).isoformat() if selected else datetime.now(REPORTING_TIMEZONE).date().isoformat()
    except ValueError: selected = datetime.now(REPORTING_TIMEZONE).date().isoformat()
    return render_template("dashboard.html", today=selected, username=session.get("username", "Basem"), surahs=enumerate(SURAH_NAMES, start=1), csrf_token=csrf_token())


@app.get("/api/dashboard")
@login_required
def dashboard_data():
    if not mongo_ready():
        return api_error("Database is unavailable. Check MONGODB_URI and your Atlas network access.", 503)
    try:
        day = parse_day(request.args.get("date", datetime.now(REPORTING_TIMEZONE).date().isoformat()))
        active_count = members.count_documents({"active": True})
        day_assignments = list(assignments.find({"date": day}).sort("createdAt", ASCENDING))
        for item in day_assignments:
            member = members.find_one({"_id": item["memberId"]})
            item["memberName"] = member["name"] if member else "Inactive member"
        assigned_member_count = len({item["memberId"] for item in day_assignments})
        return jsonify(date=day.date().isoformat(), totalMembers=active_count,
                       assignedMembers=assigned_member_count,
                       assignmentSlots=len({assignment_slot_key(a) for a in day_assignments}),
                       completed=count_status_juz(day_assignments, "completed"),
                       completedLate=count_status_juz(day_assignments, "completed_late"),
                       overdue=count_status_juz(day_assignments, "overdue"),
                       pending=count_status_juz(day_assignments, "pending"),
                       assignments=[public_assignment(a) for a in day_assignments])
    except ValueError as exc:
        return api_error(str(exc))
    except PyMongoError:
        app.logger.exception("Dashboard query failed")
        return api_error("Could not load dashboard data.", 503)


@app.get("/api/follow-up")
@login_required
def follow_up_members():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        grouped = {}
        reminder_rows = {row["assignmentId"]: row for row in reminders.find({})} if reminders is not None else {}
        for item in assignments.find({"status": "overdue"}).sort("date", ASCENDING):
            reminder = reminder_rows.get(item["_id"])
            if reminder and reminder.get("queueStatus") == "archived":
                continue
            member_id = item["memberId"]
            row = grouped.get(member_id)
            if row is None:
                member = members.find_one({"_id": member_id}) or {}
                row = grouped[member_id] = {"memberName": member.get("name", "Inactive member"),
                                            "missedDates": set(), "missedReadings": []}
            raw_date = item.get("date")
            missed_date = raw_date.date() if isinstance(raw_date, datetime) else raw_date
            row["missedDates"].add(missed_date.isoformat())
            row["missedReadings"].append({"assignmentId": str(item["_id"]), "date": missed_date.isoformat(),
                                          "juz": item.get("juz"),
                                          "whatsappSent": bool(reminder and reminder.get("deliveryStatus") == "sent")})
        result = [{"memberName": row["memberName"], "missedDates": sorted(row["missedDates"]),
                   "missedReadings": sorted(row["missedReadings"], key=lambda reading: (reading["date"], reading["juz"]))}
                  for row in grouped.values()]
        result.sort(key=lambda row: row["memberName"].casefold())
        return jsonify(members=result)
    except PyMongoError:
        app.logger.exception("Follow-up list query failed")
        return api_error("Could not load members to follow up.", 503)


@app.get("/api/members")
@login_required
def list_members():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        return jsonify(members=[serialize(m) for m in members.find({"active": True}).sort("name", ASCENDING)])
    except PyMongoError:
        app.logger.exception("Member query failed")
        return api_error("Could not load members.", 503)


@app.post("/api/members")
@login_required
def add_member():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    data = request_json_object()
    if data is None: return api_error("Request body must be a JSON object.")
    name = data.get("name", "")
    if not isinstance(name, str): return api_error("Enter a member name (up to 100 characters).")
    name = name.strip()
    if not name or len(name) > 100 or any(unicodedata.category(ch) == "Cc" for ch in name): return api_error("Enter a member name (up to 100 characters, without control characters).")
    try: phone = normalize_phone(data.get("phone"))
    except ValueError as exc: return api_error(str(exc))
    try:
        key = normalized_name(name)
        if any(normalized_name(item["name"]) == key for item in members.find({}, {"name": 1})):
            return api_error("A member with that name already exists.", 409)
        member_doc = {"name": name, "active": True, "createdAt": datetime.now(timezone.utc)}
        if phone: member_doc["phone"] = phone
        result = members.insert_one(member_doc)
        return jsonify(member=serialize(members.find_one({"_id": result.inserted_id}))), 201
    except PyMongoError:
        app.logger.exception("Member creation failed")
        return api_error("Could not add member.", 503)


@app.patch("/api/members/<member_id>")
@login_required
def deactivate_member(member_id):
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        oid = ObjectId(member_id)
        data = request_json_object()
        if data is None: return api_error("Request body must be a JSON object.")
        if "name" in data or "phone" in data:
            member_changes = {}
            if "name" in data:
                name = data.get("name", "")
                if not isinstance(name, str): return api_error("Enter a member name (up to 100 characters).")
                name = name.strip()
                if not name or len(name) > 100 or any(unicodedata.category(ch) == "Cc" for ch in name): return api_error("Enter a member name (up to 100 characters, without control characters).")
                key = normalized_name(name)
                if any(normalized_name(item["name"]) == key for item in members.find({"_id": {"$ne": oid}}, {"name": 1})):
                    return api_error("A member with that name already exists.", 409)
                member_changes["name"] = name
            if "phone" in data:
                try: phone = normalize_phone(data["phone"])
                except ValueError as exc: return api_error(str(exc))
            member_changes["phone"] = phone
            result = members.update_one({"_id": oid, "active": True}, {"$set": member_changes})
        else:
            if data.get("active") is not False: return api_error("Set active to false to deactivate this member.")
            result = members.update_one({"_id": oid, "active": True}, {"$set": {"active": False}})
        if not result.matched_count: return api_error("Active member not found.", 404)
        return jsonify(ok=True)
    except (ValueError, PyMongoError):
        app.logger.exception("Member update failed")
        return api_error("Could not deactivate member.", 400)


@app.post("/api/assignments")
@login_required
def create_assignment():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    data = request_json_object()
    if data is None: return api_error("Request body must be a JSON object.")
    try:
        if not isinstance(data.get("memberId"), str): return api_error("Select an active member.")
        member_id = ObjectId(data.get("memberId", ""))
        raw_juz = data.get("juz", 0)
        if isinstance(raw_juz, bool) or not str(raw_juz).isdigit():
            return api_error("Juz must be a whole number from 1 to 30.")
        juz = int(raw_juz)
        day = parse_day(data.get("date", ""))
        if not 1 <= juz <= 30: return api_error("Juz must be between 1 and 30.")
        if not members.find_one({"_id": member_id, "active": True}): return api_error("Select an active member.")
        if assignments.find_one({"memberId": member_id, "date": day}): return api_error("This member already has an assignment for that date.", 409)
        range_fields = parse_assignment_range(data)
        result = assignments.insert_one({"memberId": member_id, "juz": juz, "date": day, **range_fields, "status": "pending", "completedAt": None, "reportedVia": None, "createdAt": datetime.now(timezone.utc)})
        item = assignments.find_one({"_id": result.inserted_id})
        item["memberName"] = members.find_one({"_id": member_id})["name"]
        return jsonify(assignment=public_assignment(item)), 201
    except ValueError as exc:
        message = str(exc)
        return api_error(message if message.startswith(("Date", "Enter", "Surah", "Ayah", "The end")) else "Invalid member ID or Juz.")
    except PyMongoError:
        app.logger.exception("Assignment creation failed")
        return api_error("Could not create assignment. Check for a duplicate assignment.", 409)


@app.patch("/api/assignments/<assignment_id>")
@login_required
def update_assignment(assignment_id):
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    data = request_json_object()
    if data is None: return api_error("Request body must be a JSON object.")
    changes = {}
    unset_fields = {}
    try:
        if "juz" in data:
            raw_juz = data["juz"]
            if isinstance(raw_juz, bool) or not str(raw_juz).isdigit():
                return api_error("Juz must be a whole number from 1 to 30.")
            juz = int(raw_juz)
            if not 1 <= juz <= 30: return api_error("Juz must be between 1 and 30.")
            changes["juz"] = juz
        range_keys = {"startSurah", "startAyah", "endSurah", "endAyah"}
        if range_keys.intersection(data):
            changes.update(parse_assignment_range(data))
            unset_fields.update({"readingPortionIds": "", "juzTemplateId": ""})
        if "date" in data:
            new_day = parse_day(data["date"])
            old = assignments.find_one({"_id": ObjectId(assignment_id)})
            if not old: return api_error("Assignment not found.", 404)
            duplicate = assignments.find_one({"memberId": old["memberId"], "date": new_day, "_id": {"$ne": old["_id"]}})
            if duplicate: return api_error("This member already has an assignment for that date.", 409)
            changes["date"] = new_day
        if "status" in data:
            if data["status"] not in ("pending", "completed"): return api_error("Status must be pending or completed.")
            try:
                current = assignments.find_one({"_id": ObjectId(assignment_id)})
                if not current: return api_error("Assignment not found.", 404)
                changes.update(completion_change_for_assignment(data["status"], current, reported_via="admin"))
            except ValueError as exc: return api_error(str(exc))
        if not changes: return api_error("No valid changes supplied.")
        update_doc = {"$set": changes}
        if unset_fields: update_doc["$unset"] = unset_fields
        shared_group = []
        if "status" in data:
            status_fields = {key: value for key, value in changes.items()
                             if key in {"status", "completedAt", "reportedVia", "overdueAt"}}
            result, shared_group = update_shared_juz_status(current, status_fields)
            other_changes = {key: value for key, value in changes.items() if key not in status_fields}
            if other_changes or unset_fields:
                individual_update = {}
                if other_changes: individual_update["$set"] = other_changes
                if unset_fields: individual_update["$unset"] = unset_fields
                assignments.update_one({"_id": ObjectId(assignment_id)}, individual_update)
        else:
            result = assignments.update_one({"_id": ObjectId(assignment_id)}, update_doc)
        if not result.matched_count: return api_error("Assignment not found.", 404)
        item = assignments.find_one({"_id": ObjectId(assignment_id)})
        if not shared_group: shared_group = [item]
        if reminders is not None and item.get("status") in ("completed", "completed_late"):
            reminders.update_many({"assignmentId": {"$in": [row["_id"] for row in shared_group]}}, {"$set": {"status": item["status"], "preparationStatus": "resolved", "resolvedAt": datetime.now(timezone.utc)}})
        elif reminders is not None and item.get("status") == "overdue":
            reminders.update_one({"assignmentId": item["_id"]}, {"$set": {"status": "prepared", "preparationStatus": "prepared", "resolvedAt": None}})
        member = members.find_one({"_id": item["memberId"]})
        item["memberName"] = member["name"] if member else "Inactive member"
        return jsonify(assignment=public_assignment(item))
    except ValueError as exc:
        message = str(exc)
        return api_error(message if message.startswith(("Date", "Enter", "Surah", "Ayah", "The end")) else "Invalid assignment ID, date, or Juz.")
    except PyMongoError:
        app.logger.exception("Assignment update failed")
        return api_error("Could not update assignment.", 503)


def normalized_name(name):
    return "".join(ch for ch in unicodedata.normalize("NFKC", name).casefold() if ch.isalnum())


def normalize_phone(value):
    if value in (None, ""): return None
    if not isinstance(value, str): raise ValueError("Phone must use international format, for example +14155550123.")
    phone = value.strip()
    if not re.fullmatch(r"\+[1-9]\d{7,14}", phone):
        raise ValueError("Phone must use international format, for example +14155550123.")
    return phone


def assignment_order(item):
    if isinstance(item.get("slotNumber"), int): return item["slotNumber"], item.get("slotPart", "")
    row, part = source_slot(item.get("sourceRow"))
    return (row, part) if row != 999 else (999, str(item.get("_id", "")))


def assignment_slot_key(item):
    if isinstance(item.get("slotNumber"), int): return item["slotNumber"]
    row, _ = source_slot(item.get("sourceRow"))
    return row if row != 999 else str(item.get("_id", ""))


@app.post("/api/calendar/generate")
@login_required
def generate_calendar():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        data = request_json_object()
        if data is None: return api_error("Request body must be a JSON object.")
        target_raw = data.get("date", "")
        if not isinstance(target_raw, str): return api_error("Date must use YYYY-MM-DD format.")
        target = date.fromisoformat(target_raw)
        if target < BASELINE_DATE: return api_error("Select November 18, 2026 or a later date.")
        result = persist_daily_calendar(target)
        if result.get("status"):
            return api_error(result["error"], result["status"])
        if not result.get("created"):
            return api_error("A calendar already exists for this date. Existing readings were left unchanged.", 409)
        return jsonify(ok=True, **{key: value for key, value in result.items() if key != "created"}), 201
    except ValueError:
        return api_error("Date must use YYYY-MM-DD format.")
    except PyMongoError:
        app.logger.exception("Calendar generation failed")
        return api_error("Calendar generation could not be completed. Existing records were not overwritten.", 409)


@app.get("/api/calendar.xlsx")
@login_required
def export_calendar():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        day = parse_day(request.args.get("date", ""))
        items = list(assignments.find({"date": day}))
        if not items: return api_error("No assignments exist for this date.", 404)
        for item in items:
            member = members.find_one({"_id": item["memberId"]})
            item["memberName"] = member["name"] if member else "Inactive member"
            item["_portionDocs"] = assignment_portions(item)
            item["_juzTemplate"] = juz_templates.find_one({"_id": item["juzTemplateId"]}) if item.get("juzTemplateId") else juz_templates.find_one({"juz": item.get("juz")})
        incomplete = [incomplete_assignment_message(item) for item in items if not assignment_is_exportable(item)]
        if incomplete:
            return api_error("Cannot export this calendar because verified reading endpoints are missing:\n" + "\n".join(f"• {message}" for message in incomplete), 422)
        items.sort(key=assignment_order)
        rows = []
        for item in items:
            key = assignment_slot_key(item)
            if rows and rows[-1][0] == key: rows[-1][1].append(item)
            else: rows.append((key, [item]))
        worksheet_rows = []
        merges = []
        widths = [6.0, 48.0, 97.0, 22.0]
        def cell(ref, value, style):
            return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{xml_escape(str(value))}</t></is></c>'
        header_text = f"Day-{day.day}-{day.strftime('%b')}. {day.day}, {day.year}"
        worksheet_rows.append((1, 23.25, "".join(cell(f"{col}{1}", label, 1) for col, label in zip("ABCD", ("#", "Name", header_text, "Completed")))))
        visual_index = 1
        for slot_number, (_, group) in enumerate(rows, start=1):
            portions = unique_group_portions(group)
            shared_slot = len(group) > 1
            if len(portions) > 1:
                end_row = visual_index + 4
                first_xl = visual_index + 1; last_xl = end_row + 1
                merges.extend([f"A{first_xl}:A{last_xl}", f"B{first_xl}:B{last_xl}", f"C{first_xl}:C{last_xl}", f"D{first_xl}:D{last_xl}"])
                name_text = "\n& ".join(a["memberName"] for a in group)
                row_style = 3 if shared_slot else 2
                center_style = 4 if shared_slot else 2
                done = all(a.get("status") in ("completed", "completed_late") for a in group)
                merge_cells = cell(f"A{first_xl}", slot_number, center_style) + cell(f"B{first_xl}", name_text, row_style) + cell(f"D{first_xl}", "☑" if done else "☐", center_style)
                full = group[0].get("_juzTemplate")
                if full:
                    full_text = f"Juz {group[0]['juz']}: {format_range(full, 'start')} → {format_range(full, 'end')}"
                else:
                    full_text = f"Juz {group[0]['juz']}"
                detail_lines = [full_text, ""]
                for idx, portion in enumerate(portions):
                    label = portion.get("label") or ("First Half" if idx == 0 else "Second Half")
                    detail_lines.extend([f"{label}:", f"{format_range(portion, 'start', True)} → {format_range(portion, 'end', True)}"])
                merge_cells += cell(f"C{first_xl}", "\n".join(detail_lines), row_style)
                worksheet_rows.append((first_xl, 150, merge_cells))
                for rr in range(first_xl + 1, last_xl + 1): worksheet_rows.append((rr, 0.75, ""))
                visual_index = end_row + 1
            else:
                a = group[0]
                row_num = visual_index + 1
                if shared_slot:
                    names = "\n& ".join(item["memberName"] for item in group)
                    reading = f"Juz {a.get('juz', '')}: {format_portions(portions)}"
                    style, centered = 3, 4
                else:
                    names = a["memberName"]
                    reading = f"Juz {a.get('juz', '')}: {format_portions(portions)}"
                    style, centered = 2, 4
                done = all(item.get("status") in ("completed", "completed_late") for item in group)
                content = cell(f"A{row_num}", slot_number, centered) + cell(f"B{row_num}", names, style)
                content += cell(f"C{row_num}", reading, style)
                content += cell(f"D{row_num}", "☑" if done else "☐", centered)
                worksheet_rows.append((row_num, 29.25, content))
                visual_index += 1
        output = build_xlsx_package(widths, worksheet_rows, merges, visual_index)
        return send_file(output, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         as_attachment=True, download_name=f"Rancho_Masjid_Quran_Calendar_{day.date().isoformat()}.xlsx")
    except IncompleteReadingRangeError as exc: return api_error(str(exc), 422)
    except ValueError as exc: return api_error(str(exc))
    except PyMongoError:
        app.logger.exception("Calendar export failed")
        return api_error("Could not export calendar.", 503)


def format_excel_reading(item):
    portions = unique_group_portions([item])
    if not portions: return "Reading range not recorded — " + incomplete_range_message(item)
    return format_portions(portions)


def format_portions(portions):
    return " ; ".join(f"{format_range(portion, 'start')} → {format_range(portion, 'end')}" for portion in portions)


def format_range(portion, side, parentheses=False):
    surah_field, ayah_field = f"{side}Surah", f"{side}Ayah"
    if not is_positive_int(portion.get(surah_field)) or not is_positive_int(portion.get(ayah_field)):
        raise IncompleteReadingRangeError(f"Reading portion {portion.get('portionKey', portion.get('label', 'unknown'))} is missing {surah_field} or {ayah_field}.")
    surah, ayah = portion[surah_field], portion[ayah_field]
    if surah > len(SURAH_NAMES): raise IncompleteReadingRangeError(f"Reading portion has invalid {side}Surah {surah}; Surah numbers must be from 1 to 114.")
    name = SURAH_NAMES[surah - 1]
    if parentheses: return f"Surah {name} ({surah}:{ayah})"
    prefix = "" if side == "start" else "Surah "
    return f"{prefix}{name} {surah}:{ayah}"


def unique_group_portions(group):
    seen, result = set(), []
    for assignment in group:
        for portion in assignment.get("_portionDocs") or assignment_portions(assignment):
            identity = portion.get("_id") or portion.get("portionKey") or tuple(portion.get(k) for k in RANGE_FIELDS)
            if identity in seen: continue
            seen.add(identity)
            result.append(portion)
    result.sort(key=lambda p: p.get("portionIndex", 1))
    return result


def assignment_is_exportable(item):
    portions = item.get("_portionDocs") or assignment_portions(item)
    if not portions: return False
    return all(not missing_range_fields(p) and p.get("startSurah") <= len(SURAH_NAMES) and p.get("endSurah") <= len(SURAH_NAMES) for p in portions)


def incomplete_assignment_message(item):
    portions = item.get("_portionDocs") or assignment_portions(item)
    if not portions:
        return incomplete_range_message(item)
    missing = []
    for p in portions:
        fields = missing_range_fields(p)
        if p.get("startSurah", 0) > len(SURAH_NAMES): fields.append("startSurah (1-114)")
        if p.get("endSurah", 0) > len(SURAH_NAMES): fields.append("endSurah (1-114)")
        if fields: missing.append(f"{p.get('label', 'portion')} missing {', '.join(fields)}")
    return f"{item.get('memberName', 'Unnamed member')} (Juz {item.get('juz', 'unknown')}) has incomplete verified range data: {'; '.join(missing)}."


def format_excel_endpoint(item, side, parentheses=False):
    surah_field, ayah_field = f"{side}Surah", f"{side}Ayah"
    missing = [key for key in (surah_field, ayah_field) if not is_positive_int(item.get(key))]
    if missing:
        raise IncompleteReadingRangeError(incomplete_range_message(item, missing))
    surah = item[surah_field]
    ayah = item[ayah_field]
    if surah > len(SURAH_NAMES):
        raise IncompleteReadingRangeError(f"{item.get('memberName', 'Assignment')} has invalid {side}Surah {surah}; Surah numbers must be from 1 to 114.")
    name = SURAH_NAMES[surah - 1]
    if parentheses: return f"Surah {name} ({surah}:{ayah})"
    prefix = "" if side == "start" else "Surah "
    return f"{prefix}{name} {surah}:{ayah}"


class IncompleteReadingRangeError(ValueError):
    """An assignment is missing explicit, verified Surah/Ayah endpoints."""


def is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def missing_range_fields(item):
    required = ("startSurah", "startAyah", "endSurah", "endAyah")
    return [field for field in required if not is_positive_int(item.get(field))]


def incomplete_range_message(item, missing=None):
    member = item.get("memberName", "Unnamed member")
    juz = item.get("juz", "unknown")
    row = item.get("sourceRow")
    location = f", source row {row}" if row else ""
    fields = ", ".join(missing if missing is not None else missing_range_fields(item))
    reason = item.get("templateMissingReason")
    message = f"{member} (Juz {juz}{location}) is missing verified range field(s): {fields}."
    if reason: message += f" {reason}"
    return message


def build_xlsx_package(widths, rows, merges, final_row):
    """Write a minimal standards-compliant XLSX using only the Python stdlib."""
    cols = "".join(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>' for i, width in enumerate(widths, 1))
    row_xml = "".join(f'<row r="{num}" ht="{height}" customHeight="1">{cells}</row>' for num, height, cells in rows)
    merge_cells = "".join(
    '<mergeCell ref="{}"/>'.format(ref) for ref in merges
    )
    merge_xml = f'<mergeCells count="{len(merges)}">{merge_cells}</mergeCells>' if merges else ""
    sheet = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><dimension ref="A1:D{final_row}"/><sheetViews><sheetView showGridLines="0" workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/><cols>{cols}</cols><sheetData>{row_xml}</sheetData>{merge_xml}<pageMargins left="0.2" right="0.2" top="0.25" bottom="0.25" header="0.1" footer="0.1"/><pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0" paperSize="9"/></worksheet>'''
    styles = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="3"><font><sz val="11"/><name val="Arial"/></font><font><b/><sz val="17"/><name val="Arial"/></font><font><sz val="15"/><name val="Arial"/></font></fonts><fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF73E184"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFC4EDCC"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border><border><left style="thin"><color rgb="FF000000"/></left><right style="thin"><color rgb="FF000000"/></right><top style="thin"><color rgb="FF000000"/></top><bottom style="thin"><color rgb="FF000000"/></bottom><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="5"><xf xfId="0" fontId="0" fillId="0" borderId="0"/><xf xfId="0" fontId="1" fillId="2" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf><xf xfId="0" fontId="2" fillId="0" borderId="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf><xf xfId="0" fontId="2" fillId="3" borderId="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf><xf xfId="0" fontId="2" fillId="0" borderId="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '''<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>''')
        archive.writestr("_rels/.rels", '''<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>''')
        archive.writestr("xl/workbook.xml", '''<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Daily Calendar" sheetId="1" r:id="rId1"/></sheets></workbook>''')
        archive.writestr("xl/_rels/workbook.xml.rels", '''<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>''')
        archive.writestr("xl/styles.xml", styles)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    output.seek(0)
    return output


@app.get("/api/announcement")
@login_required
def announcement():
    try:
        day = parse_day(request.args.get("date", ""))
        items = list(assignments.find({"date": day}))
        items.sort(key=assignment_order)
        lines = [f"Rancho Masjid Quran Club — {day.strftime('%B')} {day.day}, {day.year}", ""]
        for item in items:
            member = members.find_one({"_id": item["memberId"]})
            name = member["name"] if member else "Inactive member"
            lines.append(f"{name}: Juz {item['juz']} — {format_excel_reading(item)}")
        return jsonify(text="\n".join(lines))
    except ValueError as exc: return api_error(str(exc))


@app.get("/api/reminders")
@login_required
def list_reminders():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        today = datetime.now(REPORTING_TIMEZONE).date()
        yesterday = today - timedelta(days=1)
        today_start = datetime.combine(today, time.min, tzinfo=timezone.utc)
        buckets = {"yesterday": [], "older": [], "completedLate": []}
        reminders_by_assignment = {row["assignmentId"]: row for row in reminders.find({})}

        overdue_items = assignments.find({"status": "overdue", "date": {"$lt": today_start}}).sort("date", ASCENDING)
        for assignment in overdue_items:
            raw_day = assignment.get("date")
            day = raw_day.date() if isinstance(raw_day, datetime) else raw_day
            reminder = reminders_by_assignment.get(assignment["_id"])
            if reminder and reminder.get("queueStatus") == "archived":
                continue
            member = members.find_one({"_id": assignment["memberId"]}) or {}
            token = reminder.get("completionToken") if reminder else None
            link = public_url("personal_completion", token=token) if token else None
            name = member.get("name", "Member")
            message = build_reminder_message(name, day, assignment["juz"], link) if link else None
            phone = member.get("phone")
            wa_url = f"https://wa.me/{phone[1:]}?text={quote(message)}" if phone and message else None
            row = {"id": str(reminder["_id"]) if reminder else None,
                   "memberName": name, "phone": phone, "assignmentDate": day.isoformat(),
                   "juz": assignment["juz"], "reading": format_excel_reading(assignment),
                   "completionLink": link, "message": message, "whatsappUrl": wa_url,
                   "status": reminder.get("status", "not_prepared") if reminder else "not_prepared",
                   "preparationStatus": reminder.get("preparationStatus", "prepared") if reminder else "not_prepared",
                   "deliveryStatus": reminder.get("deliveryStatus", "untracked") if reminder else "not_prepared",
                   "sentAt": reminder.get("sentAt").isoformat() if reminder and reminder.get("sentAt") else None,
                   "preparedAt": reminder.get("preparedAt").isoformat() if reminder and reminder.get("preparedAt") else None}
            buckets["yesterday" if day == yesterday else "older"].append(row)

        for assignment in assignments.find({"status": "completed_late"}).sort("date", DESCENDING):
            raw_day = assignment.get("date")
            day = raw_day.date() if isinstance(raw_day, datetime) else raw_day
            member = members.find_one({"_id": assignment["memberId"]}) or {}
            completed_at = assignment.get("completedAt")
            buckets["completedLate"].append({"memberName": member.get("name", "Member"),
                "assignmentDate": day.isoformat(), "juz": assignment["juz"],
                "reading": format_excel_reading(assignment),
                "completedAt": completed_at.isoformat() if completed_at else None})
        return jsonify(**buckets)
    except PyMongoError:
        app.logger.exception("Reminder listing failed")
        return api_error("Could not load reminder list.", 503)


def build_reminder_message(member_name, assignment_day, juz, completion_link):
    values = dict(reminder_template_parameters(member_name, assignment_day, juz, completion_link))
    name, juz_value, date_label, link = (values[key] for key in ("member_name", "juz_number", "assignment_date", "completion_link"))
    return (f"Assalamu Alaikum {name}, just a gentle reminder about your Quran reading assignment for {date_label}, Juz {juz_value}. "
            f"When you have a moment, please complete your reading and update your status here: {link}. JazakAllahu Khairan.")


def reminder_template_parameters(member_name, assignment_day, juz, completion_link):
    date_label = f"{assignment_day.strftime('%B')} {assignment_day.day}, {assignment_day.year}"
    return [("member_name", member_name), ("juz_number", str(juz)),
            ("assignment_date", date_label), ("completion_link", completion_link)]


def whatsapp_cloud_settings(message_type):
    phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    access_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    assignment_template = os.getenv("WHATSAPP_ASSIGNMENT_TEMPLATE_NAME", os.getenv("WHATSAPP_TEMPLATE_NAME", "quran_reading_reminder")).strip()
    overdue_template = os.getenv("WHATSAPP_OVERDUE_TEMPLATE_NAME", "").strip()
    template_name = assignment_template if message_type == "assignment" else overdue_template
    language = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en_US").strip()
    version = os.getenv("WHATSAPP_API_VERSION", "v27.0").strip()
    if not phone_number_id or not access_token:
        raise ValueError("WhatsApp Cloud API is not configured. Set WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN.")
    if not re.fullmatch(r"\d+", phone_number_id):
        raise ValueError("WHATSAPP_PHONE_NUMBER_ID must contain digits only.")
    if not template_name:
        raise ValueError("Set WHATSAPP_OVERDUE_TEMPLATE_NAME to a separately approved Meta template for overdue follow-ups." if message_type == "overdue" else "Set WHATSAPP_ASSIGNMENT_TEMPLATE_NAME to the approved Meta assignment template.")
    if not re.fullmatch(r"[a-z0-9_]{1,512}", template_name):
        raise ValueError("The configured WhatsApp template name is invalid.")
    if message_type == "overdue" and assignment_template == overdue_template:
        raise ValueError("Assignment and overdue messages must use distinct approved Meta templates.")
    if not re.fullmatch(r"[a-z]{2,3}(?:_[A-Z]{2})?", language):
        raise ValueError("WHATSAPP_TEMPLATE_LANGUAGE must be a language code such as en_US.")
    if not re.fullmatch(r"v\d+\.\d+", version):
        raise ValueError("WHATSAPP_API_VERSION must look like v27.0.")
    return phone_number_id, access_token, template_name, language, version


@app.post("/api/assignments/<assignment_id>/whatsapp")
@login_required
def send_whatsapp_reminder(assignment_id):
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        assignment_oid = ObjectId(assignment_id)
        data = request_json_object()
        if data is None: return api_error("Request body must be a JSON object.")
        message_type = data.get("messageType", "overdue")
        if message_type not in {"assignment", "overdue"}:
            return api_error("messageType must be assignment or overdue.")
        assignment = assignments.find_one({"_id": assignment_oid})
        if not assignment: return api_error("Assignment not found.", 404)
        required_status = "pending" if message_type == "assignment" else "overdue"
        if assignment.get("status") != required_status:
            return api_error("Assignment messages are only available for pending readings." if message_type == "assignment" else "Follow-up messages are only available for overdue readings.", 409)
        member = members.find_one({"_id": assignment["memberId"]})
        if not member: return api_error("Member not found.", 404)
        try:
            phone = normalize_phone(member.get("phone"))
        except ValueError as exc:
            return api_error(str(exc))
        if not phone: return api_error("Add this member's phone number before sending a WhatsApp reminder.", 400)
        try:
            phone_number_id, access_token, template_name, language, version = whatsapp_cloud_settings(message_type)
        except ValueError as exc:
            return api_error(str(exc), 503)
        public_base = urlsplit(app.config.get("PUBLIC_BASE_URL", ""))
        if public_base.scheme != "https" or not public_base.netloc:
            return api_error("Set PUBLIC_BASE_URL to the live HTTPS domain before sending WhatsApp reminders.", 503)

        reminder = reminders.find_one({"assignmentId": assignment_oid})
        if message_type == "overdue" and reminder and reminder.get("queueStatus") == "archived":
            return api_error("This reminder was archived from the follow-up list.", 409)
        delivery_field = "deliveryStatus" if message_type == "overdue" else "assignmentDeliveryStatus"
        sent_at_field = "sentAt" if message_type == "overdue" else "assignmentSentAt"
        message_id_field = "whatsappMessageId" if message_type == "overdue" else "assignmentWhatsAppMessageId"
        if reminder and reminder.get(delivery_field) == "sent":
            return jsonify(ok=True, alreadySent=True, deliveryStatus="sent"), 200

        completion_token = issue_completion_token(assignment)
        completion_link = public_url("personal_completion", token=completion_token)
        if not completion_link.startswith("https://"):
            return api_error("The personal completion link must use HTTPS.", 503)
        assignment_day = assignment.get("date")
        if isinstance(assignment_day, datetime): assignment_day = assignment_day.date()
        elif isinstance(assignment_day, str): assignment_day = date.fromisoformat(assignment_day[:10])
        now = datetime.now(timezone.utc)
        if not reminder:
            member_name = member.get("name", "Member")
            reminder_doc = {"assignmentId": assignment_oid, "memberId": member["_id"],
                "assignmentDate": assignment["date"], "status": "prepared", "preparationStatus": "prepared",
                "deliveryStatus": "not_sent", "sentAt": None, "preparedAt": now,
                "completionToken": completion_token, "memberNameSnapshot": member_name,
                "copiedAt": None, "whatsappOpenedAt": None, "resolvedAt": None}
            reminders.update_one({"assignmentId": assignment_oid}, {"$setOnInsert": reminder_doc}, upsert=True)
            reminder = reminders.find_one({"assignmentId": assignment_oid})
        if not reminder:
            return api_error("Could not prepare the reminder record.", 503)
        if reminder.get(delivery_field) == "sent":
            return jsonify(ok=True, alreadySent=True, deliveryStatus="sent"), 200

        named_parameters = reminder_template_parameters(member.get("name", "Member"), assignment_day,
                                                        assignment["juz"], completion_link)
        payload = {"messaging_product": "whatsapp", "recipient_type": "individual",
            "to": phone[1:], "type": "template",
            "template": {"name": template_name, "language": {"code": language},
                "components": [{"type": "body", "parameters": [
                    {"type": "text", "parameter_name": name, "text": value}
                    for name, value in named_parameters]}]}}
        url = f"https://graph.facebook.com/{version}/{phone_number_id}/messages"
        try:
            response = requests.post(url, headers={"Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"}, json=payload, timeout=20)
        except requests.RequestException:
            app.logger.warning("WhatsApp Cloud API request failed for assignment %s", assignment_oid)
            return api_error("WhatsApp could not be reached. The reminder was not marked as sent.", 502)
        try:
            response_data = response.json()
        except ValueError:
            response_data = {}
        if not isinstance(response_data, dict):
            response_data = {}
        if not 200 <= response.status_code < 300:
            api_error_data = response_data.get("error") or {}
            error_code = api_error_data.get("code") if isinstance(api_error_data, dict) else None
            if response.status_code == 401 or error_code == 190:
                return api_error("WhatsApp rejected the access token. Check or renew WHATSAPP_ACCESS_TOKEN; the message was not sent.", 502)
            detail = (api_error_data.get("message") if isinstance(api_error_data, dict) else None) or "Meta rejected the message."
            return api_error(f"WhatsApp did not accept the {message_type} message: {str(detail)[:300]}", 502)
        messages = response_data.get("messages") or []
        message_id = messages[0].get("id") if messages and isinstance(messages[0], dict) else None
        if not message_id:
            return api_error("WhatsApp returned no message ID. The reminder was not marked as sent.", 502)

        send_query = {"_id": reminder["_id"], delivery_field: {"$ne": "sent"}}
        if message_type == "overdue": send_query["queueStatus"] = {"$ne": "archived"}
        updates = {delivery_field: "sent", sent_at_field: now, message_id_field: message_id,
                   f"{message_type}SentVia": "whatsapp_cloud_api"}
        if message_type == "overdue":
            updates.update(status="sent", sentAt=now, sentVia="whatsapp_cloud_api",
                           messageSnapshot=build_reminder_message(member.get("name", "Member"), assignment_day,
                                                                  assignment["juz"], completion_link),
                           preparationStatus="prepared")
        result = reminders.update_one(send_query, {"$set": updates})
        if not result.matched_count:
            app.logger.error("WhatsApp accepted assignment %s but its reminder record could not be updated", assignment_oid)
            return api_error("WhatsApp accepted the message, but its send status could not be saved. Check the reminder record before retrying.", 503)
        return jsonify(ok=True, alreadySent=False, messageType=message_type, deliveryStatus="sent",
                       acceptedByWhatsApp=True, messageId=message_id), 200
    except ValueError:
        return api_error("Invalid assignment ID or assignment date.")
    except PyMongoError:
        app.logger.exception("WhatsApp reminder could not be recorded")
        return api_error("Could not prepare or record the WhatsApp reminder.", 503)


def archive_older_overdue_reminders(now=None, archived_by="admin"):
    """Archive only overdue follow-up queue entries older than yesterday."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None: now = now.replace(tzinfo=timezone.utc)
    yesterday = now.astimezone(REPORTING_TIMEZONE).date() - timedelta(days=1)
    yesterday_start = datetime.combine(yesterday, time.min, tzinfo=timezone.utc)
    older = list(assignments.find({"status": "overdue", "date": {"$lt": yesterday_start}}))
    archived = 0
    archived_at = now.astimezone(timezone.utc)
    for assignment in older:
        query = {"assignmentId": assignment["_id"]}
        reminder = reminders.find_one(query)
        if reminder:
            if reminder.get("queueStatus") == "archived":
                continue
            result = reminders.update_one({"_id": reminder["_id"], "queueStatus": {"$ne": "archived"}},
                {"$set": {"queueStatus": "archived", "archivedAt": archived_at, "archivedBy": archived_by}})
            archived += result.modified_count
            continue
        placeholder = {"assignmentId": assignment["_id"], "memberId": assignment["memberId"],
            "assignmentDate": assignment["date"], "status": "archived", "preparationStatus": "not_prepared",
            "deliveryStatus": "not_sent", "queueStatus": "archived", "preparedAt": None,
            "sentAt": None, "archivedAt": archived_at, "archivedBy": archived_by}
        try:
            reminders.insert_one(placeholder)
            archived += 1
        except DuplicateKeyError:
            reminder = reminders.find_one(query)
            if reminder and reminder.get("queueStatus") != "archived":
                result = reminders.update_one({"_id": reminder["_id"], "queueStatus": {"$ne": "archived"}},
                    {"$set": {"queueStatus": "archived", "archivedAt": archived_at, "archivedBy": archived_by}})
                archived += result.modified_count
    return archived


@app.post("/api/reminders/older/archive")
@login_required
def clear_older_overdue_reminders():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    data = request_json_object()
    if data is None: return api_error("Request body must be a JSON object.")
    try:
        cleared = archive_older_overdue_reminders(archived_by=session.get("username", "admin"))
        return jsonify(ok=True, cleared=cleared, assignmentsPreserved=True)
    except PyMongoError:
        app.logger.exception("Older overdue reminder archive failed")
        return api_error("Could not archive older overdue reminders. Assignment records were preserved.", 503)


@app.post("/api/reminders/<reminder_id>/action")
@login_required
def track_reminder_action(reminder_id):
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    data = request_json_object()
    if data is None: return api_error("Request body must be a JSON object.")
    action = data.get("action")
    if action not in ("copied", "whatsapp_opened", "mark_sent"): return api_error("Action must be copied, whatsapp_opened, or mark_sent.")
    try:
        oid = ObjectId(reminder_id)
        reminder = reminders.find_one({"_id": oid})
        if not reminder: return api_error("Reminder not found.", 404)
        if reminder.get("queueStatus") == "archived": return api_error("This reminder was archived from the follow-up queue.", 409)
        assignment = assignments.find_one({"_id": reminder["assignmentId"], "status": "overdue"})
        if not assignment: return api_error("This assignment is no longer overdue.", 409)
        now = datetime.now(timezone.utc)
        if action == "mark_sent":
            if reminder.get("deliveryStatus") == "sent":
                sent_at = reminder.get("sentAt")
                return jsonify(ok=True, alreadySent=True, preparationStatus=reminder.get("preparationStatus", "prepared"),
                    deliveryStatus="sent", timestamp=sent_at.isoformat() if sent_at else None)
            result = reminders.update_one({"_id": oid, "deliveryStatus": {"$ne": "sent"}}, {"$set": {"deliveryStatus": "sent", "sentAt": now}})
            if not result.matched_count: return api_error("Reminder was already marked sent.", 409)
            return jsonify(ok=True, alreadySent=False, preparationStatus=reminder.get("preparationStatus", "prepared"), deliveryStatus="sent", timestamp=now.isoformat())
        field = "copiedAt" if action == "copied" else "whatsappOpenedAt"
        reminders.update_one({"_id": oid}, {"$set": {"preparationStatus": "prepared", field: now}})
        return jsonify(ok=True, preparationStatus="prepared", deliveryStatus=reminder.get("deliveryStatus", "untracked"), timestamp=now.isoformat())
    except (ValueError, PyMongoError):
        app.logger.exception("Reminder action tracking failed")
        return api_error("Could not record reminder action.", 400)


@app.post("/api/completion-links")
@login_required
def create_completion_links():
    if not mongo_ready(): return api_error("Database is unavailable.", 503)
    try:
        data = request_json_object()
        if data is None: return api_error("Request body must be a JSON object.")
        day = parse_day(data.get("date", ""))
        items = list(assignments.find({"date": day}).sort("slotNumber", ASCENDING))
        serializer = URLSafeSerializer(app.config["SECRET_KEY"], salt="quran-dashboard-personal-completion-v1")
        links = []
        for item in items:
            nonce = item.get("completionLinkNonce")
            if not nonce:
                nonce = secrets.token_urlsafe(32)
                assignments.update_one({"_id": item["_id"], "completionLinkNonce": {"$exists": False}}, {"$set": {"completionLinkNonce": nonce}})
                item = assignments.find_one({"_id": item["_id"]})
                if not item: continue
                nonce = item.get("completionLinkNonce") or nonce
            token = serializer.dumps({"assignmentId": str(item["_id"]), "memberId": str(item["memberId"]), "nonce": nonce})
            member = members.find_one({"_id": item["memberId"]})
            links.append({"assignmentId": str(item["_id"]), "memberName": member["name"] if member else "Inactive member",
                          "phone": member.get("phone") if member else None, "juz": item["juz"],
                          "link": public_url("personal_completion", token=token)})
        return jsonify(links=links)
    except ValueError as exc: return api_error(str(exc))
    except PyMongoError:
        app.logger.exception("Completion link creation failed")
        return api_error("Could not create completion links.", 503)


def resolve_personal_token(token):
    serializer = URLSafeSerializer(app.config["SECRET_KEY"], salt="quran-dashboard-personal-completion-v1")
    payload = serializer.loads(token)
    assignment = assignments.find_one({"_id": ObjectId(payload.get("assignmentId", ""))})
    if not personal_token_matches(payload, assignment): abort(404)
    member = members.find_one({"_id": assignment["memberId"]})
    return assignment, member


@app.route("/complete/<token>", methods=["GET", "POST"])
def personal_completion(token):
    if not mongo_ready(): return "Database is unavailable.", 503
    try:
        item, member = resolve_personal_token(token)
    except (BadSignature, ValueError, TypeError): abort(404)
    if not member: abort(404)
    raw_date = item.get("date")
    assignment_id = item["_id"]
    assignment_juz = item.get("juz")
    completion_nonce = item.get("completionLinkNonce")
    item["dateLabel"] = raw_date.strftime("%B %d, %Y") if isinstance(raw_date, datetime) else str(raw_date)[:10]
    item["memberName"] = member.get("name", "Member")
    item = public_assignment(item)
    if request.method == "POST":
        status = request.form.get("status")
        if status != "completed":
            return render_template("personal_completion.html", member=member, item=item, token=token,
                error="This personal link can only report the assigned reading as completed.", csrf_token=csrf_token()), 400
        if item.get("status") in ("completed", "completed_late"):
            return render_template("personal_completion.html", member=member, item=item, token=token,
                saved=True, already_completed=True, csrf_token=csrf_token())
        if item.get("status") not in ("pending", "overdue"):
            return render_template("personal_completion.html", member=member, item=item, token=token,
                error="This assignment cannot be updated from this link.", csrf_token=csrf_token()), 409
        try: changes = completion_change_for_assignment("completed", item, reported_via="personal_link")
        except ValueError as exc: return render_template("personal_completion.html", member=member, item=item, token=token, error=str(exc), csrf_token=csrf_token()), 400
        item_id = assignment_id
        linked_assignment = assignments.find_one({"_id": item_id, "memberId": ObjectId(item["memberId"]),
            "completionLinkNonce": completion_nonce, "status": {"$in": ["pending", "overdue"]}})
        if not linked_assignment:
            latest = assignments.find_one({"_id": item_id, "memberId": ObjectId(item["memberId"]), "completionLinkNonce": completion_nonce})
            if latest and latest.get("status") in ("completed", "completed_late"):
                latest["memberName"] = member.get("name", "Member")
                latest["dateLabel"] = raw_date.strftime("%B %d, %Y") if isinstance(raw_date, datetime) else str(raw_date)[:10]
                return render_template("personal_completion.html", member=member, item=public_assignment(latest), token=token,
                    saved=True, already_completed=True, csrf_token=csrf_token())
            abort(409)
        result, shared_group = update_shared_juz_status(
            {"date": raw_date, "juz": assignment_juz}, changes)
        if not result.matched_count:
            latest = assignments.find_one({"_id": item_id, "memberId": ObjectId(item["memberId"]), "completionLinkNonce": completion_nonce})
            if latest and latest.get("status") in ("completed", "completed_late"):
                latest["memberName"] = member.get("name", "Member")
                latest["dateLabel"] = raw_date.strftime("%B %d, %Y") if isinstance(raw_date, datetime) else str(raw_date)[:10]
                return render_template("personal_completion.html", member=member, item=public_assignment(latest), token=token,
                    saved=True, already_completed=True, csrf_token=csrf_token())
            abort(409)
        if reminders is not None:
            reminders.update_many({"assignmentId": {"$in": [row["_id"] for row in shared_group]}}, {"$set": {"status": changes["status"],
                "preparationStatus": "resolved", "resolvedAt": datetime.now(timezone.utc)}})
        item = assignments.find_one({"_id": item_id, "memberId": ObjectId(item["memberId"])})
        if not item: abort(404)
        item["memberName"] = member.get("name", "Member")
        item["dateLabel"] = raw_date.strftime("%B %d, %Y") if isinstance(raw_date, datetime) else str(raw_date)[:10]
        item = public_assignment(item)
        return render_template("personal_completion.html", member=member, item=item, token=token, saved=True, already_completed=False, csrf_token=csrf_token())
    return render_template("personal_completion.html", member=member, item=item, token=token, csrf_token=csrf_token())


start_daily_review_scheduler()

if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
