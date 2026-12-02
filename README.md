# Quran Recitation Management Dashboard

A small private organizer dashboard for Rancho Masjid Quran Club, built with Flask, MongoDB Atlas, Jinja, and vanilla JavaScript.

## Setup

1. Install Python 3.10 or newer and create a virtual environment: `python -m venv .venv` then activate it.
2. Install packages: `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`. Set `ADMIN_USERNAME`, `ADMIN_PASSWORD`, a long random `SECRET_KEY`, and your MongoDB Atlas `MONGODB_URI`. Set `PUBLIC_BASE_URL` to the public HTTPS origin in production (for example `https://quran.example.org`); leave it blank locally to use the current request host. In Atlas, allow your IP in Network Access and create a database user. The app creates the `quran_dashboard` database and indexes when it connects.
4. Start the app with `python app.py`, then open http://127.0.0.1:5000/login. The default organizer username is `basem`; use the password you configured.

For production, set `COOKIE_SECURE=true`, disable debug mode, and serve Flask behind HTTPS. There is no public registration. Member and assignment data is stored in MongoDB; an unavailable database is reported in the dashboard.

## Assignment records

Each assignment stores the member ObjectId, UTC date, Juz number, explicit start/end Surah numbers and Ayah numbers, status, and `completedAt`. The Surah selectors show the canonical name and number; the app stores the selected Surah number and never derives a reading range from the Juz. The unique member/date index allows different members to share a Juz while preventing duplicate same-day assignments for one member. Existing assignments are left unchanged; records without range fields are shown as “Reading range not recorded” until an organizer edits them.

## Daily calendar and organizer tools

The authenticated dashboard has a target date picker (preserved in the page URL across refreshes) and **Generate Today's Calendar** button. Generation uses the verified Nov. 18, 2026 roster as the baseline, advances each active baseline member one Juz per calendar day, and wraps Juz 30 to Juz 1. It creates 26 individual assignments across the 25 source slots. A date is generated once; existing records cause a conflict response and are never rewritten. Juz templates and their portions are stored separately. A generated assignment references the verified portions for its target Juz; one assignment may reference multiple portions, while multiple members may reference one shared portion. The number of readers does not determine the number of portions. The November 18 baseline still has 25 slots across 26 people; its omitted five-Juz window rotates with the assignments.

The member panel supports adding, editing, and deactivating members. Deactivation preserves assignment history. Dashboard totals distinguish active individual members, assigned individuals, and spreadsheet assignment slots. Pending assignments move to overdue at 10:00 AM America/Los_Angeles the day after assignment. A report after that deadline is `completed_late`; overdue means no report was received, not that the reading was not done. Assignment completion can be toggled by Basem or reported later through a member-specific link; both paths store the completion time. Personal links are signed and scoped to one dated assignment. They do not provide admin access.

**Export Excel** downloads a printable `.xlsx` with the screenshot's four-column green-header layout, black cell borders, member order, shared-reading highlight, and checkbox column. **WhatsApp text** prepares the selected date's assignments and offers a clipboard button; Basem pastes the message into WhatsApp himself.

All state-changing routes require the session CSRF token. The public completion page only accepts its signed assignment token and a valid CSRF token.

## Canonical Juz templates

The complete verified Juz boundaries supplied by the organizer are in `import_data/juz_reading_templates.json`. The insert-only migration stores 30 Juz templates and 31 reading portions (Juz 6 has the two screenshot-confirmed halves). It preserves the November 18 member templates and all dated assignments. Preview with `.quran_dashboard/bin/python import_juz_templates.py`; commit missing records with `.quran_dashboard/bin/python import_juz_templates.py --commit`. Existing conflicting records stop the migration.

New generated assignments reference portion IDs. Legacy generated records with missing ranges are resolved at read time against the newly verified Juz/portion templates; their MongoDB documents are not backfilled or rewritten. The Excel export still validates that every referenced portion has all four endpoints.

## Daily review and individual reminders

The app's idempotent background review checks the 10:00 AM cutoff in `REPORTING_TIMEZONE` (default `America/Los_Angeles`). Pending assignments past deadline become overdue; each overdue assignment gets at most one reminder document. The dashboard shows one follow-up entry per member, with each missed date/Juz listed beneath their name. Reports remain attached to their original dated assignment, and later reports become `completed_late`.

### WhatsApp Cloud API reminders

Member Links sends an assignment message for the selected pending reading. Members to Follow Up sends an overdue message only for assignments whose status is overdue. Set `WHATSAPP_PHONE_NUMBER_ID` and `WHATSAPP_ACCESS_TOKEN` in the server's `.env`; never commit those values. `WHATSAPP_ASSIGNMENT_TEMPLATE_NAME` defaults to the existing `WHATSAPP_TEMPLATE_NAME` (`quran_reading_reminder`). Set `WHATSAPP_OVERDUE_TEMPLATE_NAME` to a different, separately approved Meta template name for follow-ups. Both templates must use the approved language configured by `WHATSAPP_TEMPLATE_LANGUAGE` (default `en_US`). `WHATSAPP_API_VERSION` defaults to `v27.0`. Sending also requires `PUBLIC_BASE_URL` to be the public HTTPS origin so the personal completion link works on a phone.

The configured approved templates must use named body parameters exactly `member_name`, `juz_number`, `assignment_date`, and `completion_link`. Assignment and overdue text must be approved as distinct templates; the app does not invent or send unapproved wording. Template messages are used outside the 24-hour customer-service window. Meta determines whether a test recipient is permitted for a test number. A successful API response with a message ID is recorded as accepted/sent, not as a delivery receipt. API errors leave that message type unsent so Basem can retry.

## Tests

Run the local logic and route tests with `.quran_dashboard/bin/python -m unittest discover -s tests -v`. The suite checks rotation and wraparound, portion cardinality, 30 Juz / 31 portions, Nov. 22 Junaid Juz, 26 people / 25 slots, date persistence, duplicate prevention, 10:00 AM overdue transitions, idempotent reminder creation, late completion timestamps, login protection, and member-specific completion permissions.

## Initial November 18 roster import

The import is separate from the web UI. Transcribe the spreadsheet into `import_data/november_18_2026_roster.json`, keeping one item per person. A range may be `null` only when the source has no range; partial source ranges retain nulls for missing endpoints and appear as warnings. Use distinct people for row 15 and each Juz 6 entry. Keep the reported Juz 17 issue in `ambiguities`; do not fabricate a row.

1. Generate a preview and validation report: `.quran_dashboard/bin/python import_nov18.py`.
2. Review `import_previews/november_18_2026_preview.json`. It lists additions, conflicts, missing ranges, and available Nov. 14–18 rotation history. Any validation error blocks commit.
3. Commit only after review: `.quran_dashboard/bin/python import_nov18.py --commit --review import_previews/november_18_2026_preview.json`, then type `IMPORT NOVEMBER 18` at the prompt.

Commit takes a restricted Extended JSON backup of the three affected collections first and uses an Atlas transaction. Existing member, template, or assignment records are never overwritten; identical rows are skipped, conflicts block the import. Re-running the same import is idempotent. The preview audits the known Junaid rotation history, but the import creates only November 18 data and does not generate future assignments.
