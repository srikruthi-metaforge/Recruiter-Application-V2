# Bonvoice Automated Screening Call Integration — Approach

> **Status:** Proposal / Pre-implementation (waiting on Bonvoice account API docs & product confirmations).
> **Scope:** Automated outbound **basic screening calls** only (availability, notice period, current/expected CTC, preferred location), saving **call recordings**, **transcripts**, and **structured screening notes** inside `Recruiter-Application-V2`.

---

## 1. Key Clarification (Bonvoice vs Voice AI)

**Bonvoice** provides the **cloud telephony layer** (outbound dialing, IVR playback, call recording, webhooks/call logs). Choose one of two modes for the conversation itself:

| Mode | How it works | Best for |
|---|---|---|
| **Option A — IVR + Record + AI Notes** *(Recommended first)* | Bonvoice plays fixed screening prompts and records the candidate's answers → webhook sends `RecordingUrl` → `python-api` transcribes & extracts structured JSON notes. | Fast, reliable, low cost for 3–5 fixed screening questions. |
| **Option B — Live Conversational AI Voice Agent** | Bonvoice SIP/audio stream connects to a real-time Voice AI layer (e.g., Bolna, Vapi, Retell, Bland, or Gemini Live) for two-way follow-ups (*"call me at 5 PM"*, Hinglish, clarifications). | Human-like conversational screening (requires Bonvoice SIP/media-streaming support). |

---

## 2. Target Architecture (Fits Existing 3-Service Stack)

No new server process is required — everything fits into the existing **`frontend` (`3000`)**, **`backend` (`3001`)**, **`python-api` (`8000`)**, **`redis`**, and **MongoDB Atlas**.

```mermaid
flowchart LR
    UI["Next.js Frontend (3000)"] -->|"Trigger / View Calls"| BE["NestJS Backend (3001)"]
    BE -->|"Queue (hours + retries)"| Q["BullMQ / Redis"]
    Q -->|"Outbound Call API"| BV["Bonvoice Telephony"]
    BV -->|"Call Candidate + Record"| C["Candidate Phone"]
    BV -->|"POST Webhook (status + RecordingUrl)"| BE
    BE -->|"Download + Transcribe + Extract"| PY["python-api (8000)"]
    PY -->|"Save Audio + JSON Notes"| DB["MongoDB + Persistent Volume / S3"]
```

---

## 3. Component Design

### 3.1 NestJS Backend (`backend/src/modules/screening-calls/`)
- **`POST /api/v1/screening-calls/trigger`**
  - Starts a screening call for `(candidateId, requirementId)` (manual button or automatic trigger).
  - Enqueues the call job via BullMQ (respecting calling hours, rate limits, and DND/opt-out checks).
- **`POST /api/v1/screening-calls/webhook/bonvoice`**
  - Public HTTPS endpoint secured with a shared webhook secret/token.
  - **Idempotent** by Bonvoice's unique `callID`.
  - Records status (`queued`, `ringing`, `answered`, `completed`, `no-answer`, `busy`, `failed`), duration, timestamps, and `RecordingUrl`.
  - Triggers `python-api` processing once a recording is ready.
- **`GET /api/v1/screening-calls/:id/recording`**
  - Streams the **locally saved** audio file (authenticated & role-gated — never relies on expiring third-party URLs).
- **`GET /api/v1/screening-calls`** / **`PATCH /api/v1/screening-calls/:id/notes`**
  - Lists call history per candidate/requirement and allows recruiters to edit screening notes.

### 3.2 MongoDB Collection (`screening_calls`)
Suggested fields:
- `callId` *(string, unique index — Bonvoice call ID)*
- `orgId`, `requirementId`, `candidateId`, `phone`
- `triggeredBy` (`"auto"` or user ID)
- `attemptNumber` *(int)*, `status`
- `startedAt`, `endedAt`, `durationSec`
- `recordingUrl` *(original Bonvoice URL)*, `recordingPath` *(local persistent volume or S3 key)*
- `transcript` *(full text)*
- `extracted`:
  - `available` (`yes` / `no` / `callback` / `unknown`)
  - `callbackTime` *(optional)*
  - `noticePeriodDays` *(number | null)*
  - `currentCtc` *(string | null)*
  - `expectedCtc` *(string | null)*
  - `preferredLocation` *(string | null)*
  - `workModeOk` *(boolean | null)*
- `summaryNotes` *(short AI summary, editable by recruiter)*
- `errorReason` *(nullable)*
- `createdAt`, `updatedAt`

### 3.3 Unified Python API (`python-api/services/screening_calls/`)
- **`POST /v1/screening/process-recording`** (protected by `INTERNAL_AUTOMATION_API_KEY`)
  1. Immediately downloads audio from Bonvoice's `RecordingUrl` (with auth header if required) and saves to persistent storage (`data/recordings/<callId>.mp3` — mounted as a Docker volume in `docker-compose.yml`, or uploaded to S3).
  2. Transcribes audio (Gemini Audio or Whisper).
  3. Extracts structured JSON answers (`available`, `noticePeriodDays`, `currentCtc`, `expectedCtc`, `preferredLocation`, `callbackTime`) + concise recruiter `summaryNotes` using the existing Gemini configuration.
  4. Returns the structured payload to NestJS to update `screening_calls` (and optionally pre-fill missing candidate CTC/notice fields for human confirmation).

### 3.4 Queue, Retry & Safety Guardrails (BullMQ + Redis)
- **Calling window:** e.g. **10:00 AM – 7:00 PM IST**, Monday–Saturday (defer jobs outside window).
- **Retry policy:** max 2 retries on `no-answer` / `busy` (e.g. +2 hours / next business day); never retry `completed`, opted-out, or DND numbers.
- **Rate limit:** cap concurrent outbound calls to avoid carrier throttling.
- **Consent announcement:** first line of every automated call states who is calling, which role it is about, that the call is automated and recorded, and provides an opt-out option.

### 3.5 Frontend UI (Next.js)
- **`Auto Screen Call`** button on Candidate / Review modal (plus optional auto-trigger setting on confirmation/shortlist).
- **`Screening Calls`** timeline/section showing:
  - Status badge, attempt count, date/time, duration
  - Embedded `<audio controls>` player streaming `/api/v1/screening-calls/:id/recording`
  - Extracted answer pills (`Available`, `Notice Period`, `Current CTC`, `Expected CTC`, `Location`)
  - Expandable **transcript** + editable **screening notes**

---

## 4. Environment Variables to Add (in Root `.env`)

```env
# --- Bonvoice Outbound Screening ---
BONVOICE_ENABLED=false
BONVOICE_API_BASE_URL=
BONVOICE_API_KEY=
BONVOICE_ACCOUNT_ID=
BONVOICE_CALLER_ID=
BONVOICE_WEBHOOK_SECRET=
BONVOICE_CALLING_HOURS_START=10:00
BONVOICE_CALLING_HOURS_END=19:00
BONVOICE_TIMEZONE=Asia/Kolkata
BONVOICE_MAX_RETRIES=2
SCREENING_RECORDINGS_DIR=data/recordings
```

*(Never commit live credentials to Git; keep all values in root `.env` / server secrets.)*

---

## 5. Prerequisites Needed Before Implementation

### From Bonvoice Support / Portal
1. Active account with **outbound calling** and **call recording** enabled (+ DID/caller number).
2. Exact **Outbound Call / IVR API** docs (endpoint URL, HTTP method, auth header, sample `curl`).
3. Exact **Post-Call Webhook** sample JSON payload (field names for `callID`, status, duration, `RecordingUrl`).
4. **Recording download rules** (expiration window and whether auth headers are required).
5. **SIP / audio streaming docs** *(only if choosing Option B)*.

### Infrastructure (On-Premise)
1. **Public HTTPS webhook URL** reachable by Bonvoice (reverse proxy + domain, or Cloudflare Tunnel / ngrok for testing).
2. **Persistent storage** for audio files (Docker volume mapped to `data/recordings` or S3).
3. **Redis running** (already included in `docker-compose.yml`).

### Product Decisions
1. **Mode:** Option A *(IVR + record + AI notes)* vs Option B *(live AI voice agent)*.
2. **Exact screening questions** (default: Availability, Notice Period, Current CTC, Expected CTC, Preferred Location / Work Mode).
3. **Trigger:** manual button only, automatic on candidate confirm/add, or both.
4. **Permissions:** which roles can trigger screening calls and play recordings.
5. **Opening consent script** wording.

---

## 6. Recommended Build Order
1. Implement internal foundation behind a clean provider interface: `screening_calls` schema, BullMQ queue/rules, `python-api` recording downloader + transcription/extraction endpoint, recording stream route, and UI audio player/notes card.
2. Plug in Bonvoice's exact Outbound Call API + webhook payload mapping once docs arrive.
3. Add a persistent `screening_recordings` volume to `docker-compose.yml`.
4. Test end-to-end with 1–2 internal test numbers over HTTPS tunnel (recording saved, audio plays in UI, transcript & notes extracted, retries work on no-answer, DND/hours respected).
