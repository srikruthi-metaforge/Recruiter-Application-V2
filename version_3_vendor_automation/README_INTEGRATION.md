# Vendor automation – integration guide

This package contains only the vendor automation:

1. **Send** a requirement to vendors by email (Microsoft Graph, from an allowed vendor mailbox).
2. **Read vendor replies** from those mailboxes, match them to the requirement, download resumes,
   parse them (text, OCR, Gemini), and create candidate records for review.

Not included (the integrating team provides these):
- the user interface (the Flask screens were a temporary tool for testing),
- the database: no database file, table definitions or connection code is shipped,
- user login,
- requirement extraction from client emails.

The code is the same as in the full project, ported from SQLite (`sqlite3`) to MongoDB (`pymongo`)
with no behavior changes. The application passes in a `pymongo` `Database` instance (or a
`connect` function returning one; see `vendor_sourcing.db.connect_mongo` and section 2).

## Folder layout

```
src/outlook_graph.py          Graph token (client credentials)
src/vendor_sourcing/
  db.py                       MongoDB connection, integer sequence IDs, indexes, transaction helper
  dispatch/                   send to vendors (dispatch_service.py, graph_mail.py)
  replies/                    reply sync: 5 stages, scheduler, review actions, resume parsing
tests/                        unit tests that need no database
```

## Setup

```bash
python -m venv .venv
```
```bash
.venv/bin/pip install -r requirements.txt
```
```bash
cp .env.example .env
```
Fill in `.env`, put `src/` on the Python path, then check:
```bash
.venv/bin/python -m pytest -q tests
```

Tesseract must be installed for OCR of scanned resumes (`TESSERACT_CMD` if it is not on PATH).

## 1. Sending to vendors

```python
from vendor_sourcing.db import connect_mongo
from vendor_sourcing.dispatch.dispatch_service import preview_dispatch, send_dispatch, retry_dispatch

conn = connect_mongo()   # returns a pymongo Database with indexes ensured
preview = preview_dispatch(req=req, vendors=vendors, user_email=me, user_role=role)   # no email sent
results = send_dispatch(conn=conn, req=req, vendors=vendors, user_email=me, user_role=role,
                        overrides=None)   # sends; one result per vendor
retry_dispatch(conn=conn, comm_log_id=..., user_email=me, user_role=role)        # resend a failed one
```

Rules checked before sending:
- `user_email` must be in `GRAPH_VENDOR_MAILBOXES`;
- `user_role` must be `vendor_manager`, `admin` or `superadmin`;
- the requirement must have a vendor budget (`vendor_budget`), and each vendor must be active and have a To email.

`overrides` lets the user edit per vendor before sending: `{"<vendor id>": {"to", "cc", "subject", "html"}}`.

`req` is a dict with the requirement fields. Fields used: `job_id`, `client_jd_id`, `job_title`,
`skills`, `mandatory_skills`, `good_to_have_skills`, `soft_skills`, `job_description`, `experience`,
`overall_experience`, `relevant_experience`, `location`, `work_mode`, `employment_type`,
`notice_period`, `number_of_positions`, `vendor_budget`, `monthly_budget`, `budget_currency`,
`client_poc`, `client_lead_poc`, `internal_poc`, `requirement_from`, and `payload`
(the stored requirement JSON, used for the JD block).

`vendors` is a list of rows from the `vendors` table (`id`, `company_name`, `primary_email`, `cc_emails`, active).

Each send writes `vendor_dispatches` and `communication_logs`. The subject carries the requirement
tag, which is how replies are matched back.

## 2. Reading vendor replies

The application gives a function that returns a `pymongo` `Database` with indexes in place
(e.g. `connect_mongo`). After each scheduled run, the scheduler calls `conn.client.close()` for a
`pymongo.database.Database` (or `conn.close()` on custom wrapper objects).

```python
from vendor_sourcing.db import connect_mongo
from vendor_sourcing.replies.reply_scheduler import run_vendor_reply_sync_once, start_vendor_reply_scheduler
from vendor_sourcing.replies.pipeline import run_phase2_pipeline

run_vendor_reply_sync_once(connect_mongo)       # one run
start_vendor_reply_scheduler(connect_mongo)     # background thread, every VENDOR_REPLY_POLL_SECONDS (default 120)
run_phase2_pipeline(conn)                       # one run with a Database you manage
```

Stages: 1 read inbox → 2 match to requirement/vendor → 3 attachments (download, size check, optional
virus scan) → 4 resume parsing → 5 link to candidates (duplicates flagged).

Reply sync only **reads** the mailboxes (Graph GET). It does not send and does not mark mail as read.
The only outgoing POST is to Gemini for resume parsing. A file lock (`VENDOR_REPLY_LOCK_PATH`)
stops two runs at the same time.

## 3. Review actions (for the UI the team builds)

In `vendor_sourcing/replies/review_service.py`, all take `conn`:
`list_requirement_review_candidates`, `edit_requirement_candidate`, `confirm_requirement_candidate`,
`reject_requirement_candidate`, `resolve_duplicate_decision`, `manual_entry_for_failed_resume`,
`validate_vendor_candidate_for_submission`, `mark_vendor_candidate_submitted`.
Each writes `candidate_audit_logs`.

## Database the application must provide

No database server ships with this package. Every function takes a `pymongo.database.Database`
object (named `conn` for compatibility). Use `vendor_sourcing.db.connect_mongo()` or call
`vendor_sourcing.db.ensure_indexes(db)` once on startup.

Integer `id` fields are allocated atomically via the `counters` collection
(`vendor_sourcing.db.next_id`), keeping all foreign keys and API return shapes identical to the
original SQLite implementation. Stage 5 uses MongoDB multi-document transactions on replica sets
and falls back cleanly on standalone servers.

Collections and fields the automation reads and writes:

- `vendors`: id, company_name, location, contact_name, primary_email, cc_emails, phone, is_active, created_at, updated_at
- `vendor_dispatches`: id, requirement_id, vendor_id, comm_log_id, vendor_budget_snapshot, jd_snapshot_json, conversation_id, internet_message_id, subject_tag, sent_by, sent_at, created_at
- `communication_logs`: id, requirement_id, vendor_id, from_email, to_emails_json, cc_emails_json, subject, body_html, status, graph_draft_id, conversation_id, internet_message_id, sent_by, sent_at, error_reason, created_at, updated_at
- `vendor_replies`: id, mailbox, graph_message_id, internet_message_id, in_reply_to, references_json, conversation_id, from_email, subject, body_preview, body_text, received_at, dispatch_id, requirement_id, vendor_id, comm_log_id, match_status, match_method, match_reason, attachments_fetched, status, created_at
- `vendor_resume_files`: id, reply_id, graph_attachment_id, requirement_id, vendor_id, candidate_submission_id, original_filename, stored_path, content_type, file_size, is_inline, sha256, scan_status, processing_status, retry_count, parse_status, extracted_fields_json, validation_flags_json, parser_version, model_name, parsed_at, error_reason, identity_status, quarantined_path, extracted_name, extracted_email, extracted_phone, extracted_skills_json, extracted_experience, raw_text_preview, missing_fields_json, completeness_score, email_body_values_json, parse_source, created_at
- `vendor_inbox_sync_state`: id, mailbox, folder_id, delta_link, last_successful_sync_at, last_error, created_at, updated_at
- `candidates`: id, full_name, email, phone, email_normalized, phone_e164, skills, total_experience_years, location, current_company, education, created_at, updated_at
- `requirement_candidates`: id, requirement_id, candidate_id, review_status, duplicate_status, possible_duplicate_of_candidate_id, relevant_experience_years, current_ctc, expected_ctc, ctc_currency, ctc_period, notice_period_days, reviewed_by_user_id, reviewed_at, rejection_reason, candidate_submission_id, source_type, source_label, vendor_note, submission_id, created_by_user_id, created_at, updated_at
- `requirement_candidate_sources`: id, requirement_candidate_id, attachment_id, created_at, jd_match_score, match_details_json, source_note, jd_snapshot_hash
- `candidate_audit_logs`: id, requirement_id, requirement_candidate_id, candidate_id, attachment_id, action, actor_email, actor_role, changes_json, reason, created_at

Read only (the requirements table of the main application): `metaforge_requirements`
(job_id, client_jd_id, payload_json, vendor_budget).

Files (not database): resumes are saved under `VENDOR_RESUMES_DIR` / `VENDOR_RESUME_STORAGE_DIR`, and a
lock file at `VENDOR_REPLY_LOCK_PATH` (default `data/vendor_reply_pipeline.lock`) stops two reply runs at once.

## Environment variables

See `.env.example`. Required: `MONGODB_URI`, `MONGODB_DB_NAME`, `AZURE_TENANT_ID`,
`AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `GRAPH_VENDOR_MAILBOXES`, and
`RESUME_GEMINI_API_KEY` or `GEMINI_API_KEY`.

Defaults when MongoDB env vars are omitted: `MONGODB_URI=mongodb://localhost:27017` and
`MONGODB_DB_NAME=metaforge_recruiter_v2`.

## Notes for the integrating team

- `OUTBOUND_EMAIL_ENABLED` is **not** checked by `send_dispatch`. Calling it sends real email.
  In test environments, use test vendor addresses or pass `draft_creator` / `draft_sender` stubs.
- Sending the same requirement to the same vendor twice is allowed (no duplicate block).
- Internal-domain replies are ignored: `INTERNAL_EMAIL_DOMAINS` (default `metaforgeit.com`); the
  clean-up in `reply_sync_service.py` checks `.endswith("@metaforgeit.com")`.
- Resume file paths are stored as absolute paths; moving the resume folder needs a path update.
- `dispatch_service.py` optionally imports `requirement_parser` (requirement extraction, not in this
  package) to cut one requirement's JD out of a multi-requirement email. Without it, it falls back
  to the stored `job_description`. No error is raised.
- The full vendor test suite needs a database, so it stays in the main project; only the tests that
  need no database are included here.
