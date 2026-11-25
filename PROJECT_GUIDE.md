# UWSD (`delhack`) — Complete Project Guide

> **UWSD** — a campus/hostel security platform built as a hackathon monorepo.
> Live face recognition → risk classification → real-time fan-out to a web dashboard, a guard mobile app, email, and push notifications. Plus a visitor QR pass system.

This document is the single reference for understanding the project: what it is, how every piece works, how data flows, how to run it, what is real vs. mocked, and what is broken or missing.

---

## Table of contents

1. [TL;DR](#1-tldr)
2. [The domain model in one page](#2-the-domain-model-in-one-page)
3. [System architecture](#3-system-architecture)
4. [Repository map](#4-repository-map)
5. [Component deep dive](#5-component-deep-dive)
6. [Database schema](#6-database-schema)
7. [Complete API reference](#7-complete-api-reference)
8. [End-to-end flows](#8-end-to-end-flows)
9. [Setup from scratch](#9-setup-from-scratch)
10. [Running the system](#10-running-the-system)
11. [Configuration & ports](#11-configuration--ports)
12. [Real vs. mocked — honest inventory](#12-real-vs-mocked--honest-inventory)
13. [Known issues, bugs & gotchas](#13-known-issues-bugs--gotchas)
14. [Improvement roadmap](#14-improvement-roadmap)
15. [Troubleshooting](#15-troubleshooting)
16. [Glossary](#16-glossary)
17. [Explain it like I'm new here](#17-explain-it-like-im-new-here)

---

## 1. TL;DR

**What it does.** A webcam watches an entrance. Every detected face is converted into a 512-dimension numeric fingerprint (an *embedding*) by InsightFace. The FastAPI backend compares that fingerprint against two tables in PostgreSQL using pgvector cosine distance and returns one of three verdicts:

| Verdict | Meaning | Matched against |
|---|---|---|
| 🟢 **GREEN** | Known, authorised person | `public.users` |
| 🟡 **YELLOW** | Registered visitor with a pass | `visitor.visitors` |
| 🔴 **RED** | Unknown — potential intruder | nothing matched |

The verdict is broadcast over Socket.IO to a Next.js dashboard and an Expo mobile app. On **RED**, the backend additionally fires a Gmail SMTP email and an Expo push notification, and the camera loop plays a local alert sound.

Separately, visitors can be issued a **QR pass** (`VISITOR:<uuid>`) valid for 2 hours. A guard scans it in the mobile app to validate entry and to check the visitor out.

**Stack at a glance.**

| Layer | Technology |
|---|---|
| Vision | OpenCV, InsightFace (`buffalo_l`), ONNX Runtime, custom centroid tracker |
| Backend | Python 3, FastAPI, Uvicorn, SQLAlchemy (async), asyncpg |
| Database | PostgreSQL + **pgvector** extension |
| Realtime | Node.js, Express 5, Socket.IO 4 |
| Web UI | Next.js 16, React 19, Tailwind CSS 4, Recharts, lucide-react |
| Mobile | Expo SDK 54, React Native 0.81, expo-router, expo-camera, expo-notifications |
| Notifications | Gmail SMTP over SSL, Expo Push API |

**Maturity.** Working demo, not production. No authentication anywhere, several dashboard pages are static mockups, alerts are never persisted, and secrets/IPs are partly hardcoded. See [§12](#12-real-vs-mocked--honest-inventory) and [§13](#13-known-issues-bugs--gotchas).

---

## 2. The domain model in one page

There are **two distinct populations of people** and they are stored in two different tables:

- **Users** (`public.users`) — permanent members: students, staff, faculty. Enrolled once with a face photo. Matching them yields **GREEN**.
- **Visitors** (`visitor.visitors`) — temporary guests. Enrolled with a face photo *and* a phone number, and issued a time-boxed QR pass. Matching them yields **YELLOW**.

Both tables store a pgvector `embedding` column. Classification is a two-stage lookup: try users first, then visitors, then give up and call it RED.

A **visitor pass** has a lifecycle:

```
created (valid_from = now, valid_to = now + 2h, checked_out = false)
   │
   ├─ guard scans QR  → GET /api/visitor/validate/{qr}
   │      ├─ within window & not checked out → VALID  (guard admits)
   │      ├─ past valid_to OR checked_out    → EXPIRED (deny)
   │      └─ QR not in DB                    → INVALID (deny)
   │
   └─ guard taps "Check out" → POST /api/visitor/checkout/{qr} → checked_out = true
```

Note the `checked_in` column exists in the model but **is never written to** — check-in is implicit in a successful validation.

---

## 3. System architecture

### Style

A **modular monorepo of independently-run processes** — not microservices (no service discovery, no message broker, no containers). Five processes are started by hand in five terminals and talk over `localhost` HTTP and WebSockets.

### Diagram

```mermaid
flowchart TD
    Cam["📷 Webcam / OpenCV"] --> Loop

    subgraph Vision["Vision layer (Python, port 8001 optional)"]
        Loop["camera_stream.py<br/>OR stream_server.py<br/>• InsightFace embeddings<br/>• CentroidTracker IDs<br/>• 3s throttle per face"]
    end

    Loop -->|"POST /api/recognize_embedding<br/>{embedding: float[512]}"| API

    subgraph Backend["FastAPI :8000"]
        API["app/main.py<br/>routers: /api/*"]
        DE["services/decision_engine.py<br/>classify_face()"]
        API --> DE
    end

    DE <-->|"pgvector <=> cosine"| DB[("PostgreSQL + pgvector<br/>public.users<br/>visitor.visitors")]

    API -->|"POST /alert"| RT["realtime/server.js<br/>Express + Socket.IO :4000"]
    API -->|"RED only — SMTP SSL"| Mail["✉️ Gmail"]
    API -->|"RED only — Expo Push API"| Push["🔔 exp.host"]

    RT -->|"io.emit('alert')"| Dash["Next.js dashboard :3000"]
    RT -->|"io.emit('alert')"| Mob["Expo guard app"]
    Push --> Mob

    Dash -->|"POST /user/create"| API
    Mob -->|"GET /api/stats<br/>GET /api/visitor/validate/{qr}<br/>POST /api/visitor/checkout/{qr}<br/>POST /api/alerts/register-token"| API
    Dash -->|"img src (MJPEG)"| Loop
```

### Text version

```
[Webcam]
   │ OpenCV frame
   ▼
[camera_stream.py]  ──(every 3s per tracked face)──► POST :8000/api/recognize_embedding
   │  draws coloured boxes, plays sound on RED
   │
   ▼
[FastAPI :8000]
   ├─► decision_engine.classify_face()  ──► PostgreSQL pgvector (cosine)
   ├─► POST :4000/alert  ──► Socket.IO  ──┬──► Dashboard :3000
   │                                      └──► Mobile app
   ├─► send_email_alert()  (RED only) ──► smtp.gmail.com:465
   └─► send_push_notification() (RED only) ──► https://exp.host/--/api/v2/push/send
```

### Design notes

- **Fire-and-forget alerting.** The backend posts to the realtime relay with a 1-second timeout inside a bare `try/except: pass`. If the relay is down, recognition still succeeds — alerts are simply lost. There is no queue and no retry.
- **The realtime relay is intentionally dumb.** It holds no state, does no validation, and does no persistence. It is a 30-line HTTP→WebSocket adapter.
- **The vision loop owns the UI state, not the backend.** Bounding boxes and identity labels live in the Python process's `identity_map`; the backend only ever sees a bare embedding array.

---

## 4. Repository map

```
delhack/
├── app/                        # FastAPI backend
│   ├── main.py                 # app factory, CORS, router mounting, POST /user/create
│   ├── api/
│   │   ├── recognition.py      # /recognize_embedding, /recognize
│   │   ├── visitor.py          # /visitor/create, /validate, /checkout, /stats
│   │   └── alerts.py           # /alerts/register-token
│   ├── services/
│   │   ├── decision_engine.py  # ★ GREEN/YELLOW/RED classification
│   │   ├── face_service.py     # InsightFace wrapper → embedding + bbox
│   │   ├── email_service.py    # Gmail SMTP alert on RED
│   │   ├── mobile_alert_service.py  # Expo push + in-memory token store
│   │   ├── matcher.py          # ⚠️ DEAD CODE — superseded by decision_engine
│   │   └── plate_service.py    # ⚠️ DEAD CODE — easyocr ANPR stub, never imported
│   ├── models/visitor.py       # SQLAlchemy Visitor model (declared, barely used)
│   ├── schemas/visitor.py      # ⚠️ VisitorCreateRequest — declared, never used
│   ├── db/session.py           # async engine + get_db() dependency
│   └── utils/
│       ├── tracker.py          # CentroidTracker — assigns stable IDs across frames
│       └── sound.py            # macOS `afplay` Sosumi.aiff on RED
│
├── dashboard/                  # Next.js 16 web UI
│   ├── app/
│   │   ├── layout.js           # Sidebar + TopBar shell, dark theme
│   │   ├── page.js             # Overview — LIVE alerts + mock stats/chart
│   │   ├── alerts/page.js      # Alert log table — LIVE via Socket.IO
│   │   ├── live-feed/page.js   # MJPEG <img> from :8001 + Add Face button
│   │   ├── visitors/page.js    # MOCK data table
│   │   ├── vehicles/page.js    # MOCK data table
│   │   └── {night-out,parcels,reports,settings,users}/page.js   # placeholders
│   └── components/
│       ├── Sidebar.jsx         # nav, hardcoded "Vikram Singh / Guard"
│       ├── TopBar.jsx          # title, hardcoded clock + badge counts
│       └── EnrollmentModal.jsx # ★ real: POST multipart → /user/create
│
├── mobile/                     # Expo guard app
│   ├── app/
│   │   ├── _layout.tsx         # Stack nav + theme provider
│   │   ├── (tabs)/index.tsx    # Dashboard: LIVE alerts + LIVE stats + MOCK outpasses
│   │   └── scanner.tsx         # ★ QR scan → validate → checkout
│   ├── contexts/app-theme.tsx  # persisted light/dark palette (AsyncStorage)
│   └── constants/theme.ts
│
├── realtime/server.js          # Express + Socket.IO relay (:4000)
│
├── camera_stream.py            # ★ desktop OpenCV window loop
├── stream_server.py            # same logic, exposed as MJPEG at :8001/video_feed
├── seed_db.py                  # bulk-enrol every image in enrollments/ as a user
├── index.html                  # legacy standalone Socket.IO alert page
│
├── enrollments/                # face photos, filename = person's name
│   ├── Roshan Nair.jpg
│   ├── Raghav Chugh.jpg
│   └── Aakash Chaudhary.jpg
│
├── test_db.py                  # smoke: read one visitor row
├── test_db_insert.py           # smoke: POST a blank image to /user/create
├── test_matcher.py             # smoke: round-trip an embedding through pgvector
├── test_email.py               # smoke: send one RED alert email
│
├── pgvector/                   # ⚠️ vendored pgvector source (git gitlink, no .gitmodules)
├── requirements.txt            # ⚠️ incomplete — see §13
├── .env                        # gitignored — SMTP creds
├── README.md                   # short overview
├── RUN_GUIDE.md                # 5-terminal launch sequence + demo script
└── hackathon.md                # earlier architecture write-up
```

★ = core, load-bearing file. ⚠️ = problem area.

**Git state:** branch `main`, two commits (`bc8c097 final draft-1`, `af5f3b3 checking git connection`), 105 tracked files, remote `origin/main` configured.

---

## 5. Component deep dive

### 5.1 Vision layer — `camera_stream.py`

The eye of the system. A blocking `while True` loop over `cv2.VideoCapture(0)` at 640×480.

Per frame:

1. `FaceAnalysis.get(frame)` (InsightFace, CPU provider, 320×320 detection size) returns all faces with `.bbox` and `.embedding`.
2. All bboxes are fed to `CentroidTracker.update()`, which returns `{object_id: (cx, cy)}` — stable integer IDs that persist while a person stays in frame.
3. Each tracked ID is re-matched to its nearest detected face by centroid distance.
4. The last known label for that ID is drawn as a coloured rectangle: green (GREEN), yellow (YELLOW), red (RED/unknown), with `ID n | STATUS | Name | conf`.
5. **Throttling:** at most once every `INTERVAL = 3` seconds per tracked ID, the embedding is POSTed to `/api/recognize_embedding` (1s timeout). The response updates `identity_map[object_id]` — but only if this is the first result for that ID, or the new confidence exceeds `0.5` (a sticky-label heuristic that prevents flicker).
6. On a RED response, `play_alert("RED")` fires, rate-limited to once per `ALERT_COOLDOWN = 5` seconds per ID.
7. FPS is overlaid. `q` quits.

**Why the tracker matters.** Without it, every frame would be an independent detection and the system would hammer the API ~30×/second per face and flicker labels. The tracker turns "faces in this frame" into "people currently in view", enabling per-person throttling and label stability.

**`CentroidTracker` algorithm** (`app/utils/tracker.py`): classic greedy centroid association. Computes a `scipy.spatial.distance.cdist` matrix between known object centroids and new input centroids, greedily pairs the closest, registers unmatched inputs as new objects, and increments a `disappeared` counter for unmatched objects — deregistering after `max_disappeared = 20` frames.

### 5.2 Vision layer — `stream_server.py`

The same pipeline, but instead of an OpenCV window it yields JPEG-encoded frames as an MJPEG stream from `GET :8001/video_feed`. This is what the dashboard's **Live Feed** page embeds in an `<img>` tag.

**These two scripts are alternatives, not companions.** `RUN_GUIDE.md` tells you to run `camera_stream.py`; the dashboard Live Feed page needs `stream_server.py`. Running both fights over `/dev/video0`. Pick one:

- Demoing on the presenter's machine with a visible OpenCV window → `camera_stream.py`
- Demoing entirely inside the browser dashboard → `stream_server.py`

`stream_server.py` also does **not** play the alert sound (no `play_alert` import).

### 5.3 Backend — `app/main.py`

```python
load_dotenv()                       # must run before service imports read os.getenv
app = FastAPI(title="UWSD API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, ...)
app.include_router(visitor_router,     prefix="/api")
app.include_router(recognition_router, prefix="/api")
app.include_router(alerts_router,      prefix="/api/alerts")
```

It also defines `POST /user/create` inline (note: **no** `/api` prefix) — decode the uploaded image with OpenCV, extract an embedding, insert into `public.users`.

### 5.4 Backend — `services/decision_engine.py` ★

The whole risk model, in about 40 lines:

```python
THRESHOLD = 0.3

async def find_match(table, embedding, db):
    # cosine similarity = 1 - (embedding <=> query)
    # ORDER BY <=> ASC  ⇒ nearest neighbour first
    SELECT id, name, 1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
    FROM {table} WHERE embedding IS NOT NULL
    ORDER BY embedding <=> CAST(:embedding AS vector) LIMIT 1;

async def classify_face(embedding, db):
    user = await find_match("public.users", ...)
    if user and user["similarity"] > THRESHOLD:   return GREEN + name + confidence
    visitor = await find_match("visitor.visitors", ...)
    if visitor and visitor["similarity"] > THRESHOLD: return YELLOW + name + confidence
    return {"status": "RED", "confidence": 0}
```

Two things to internalise:

- `<=>` is pgvector's **cosine distance** operator. Similarity is `1 - distance`, so it ranges roughly −1…1, where 1 is identical.
- **`THRESHOLD = 0.3` is dangerously permissive.** ArcFace/`buffalo_l` embeddings of two *different* people commonly land around 0.1–0.3 cosine similarity; the same person is usually 0.5–0.8. At 0.3 you will get false GREENs. Anything from **0.45 to 0.55** is a saner starting point, tuned against your own enrolment set. This is the single highest-leverage number in the codebase.
- The RED branch returns **no `identity` key**, which is why alert emails read `Identity: None`.

### 5.5 Backend — `services/face_service.py`

Module-level singleton — the model is loaded once at import time, which is why the first `uvicorn` start is slow (it downloads/loads `buffalo_l`):

```python
app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
app.prepare(ctx_id=0, det_size=(640, 640))
```

`get_face_embedding(image)` returns the **largest** face in the frame (by bbox area) as `{"embedding": [...], "bbox": [x1,y1,x2,y2]}`, or `None` if no face is found. Note it calls `.tolist()` on the embedding, so consumers doing `hasattr(embedding, "tolist")` always take the plain-list branch.

Detection size here is 640×640 (accurate, slower); the standalone camera scripts create their own `FaceAnalysis` at 320×320 (faster, less accurate on small/far faces). **The two paths therefore use different detector settings.**

### 5.6 Backend — `services/email_service.py`

Early-returns unless `status == "RED"`. Reads `SMTP_EMAIL` / `SMTP_PASSWORD` from the environment; if unset, logs and returns. Sends an HTML email **from the alert address to itself** over `smtplib.SMTP_SSL("smtp.gmail.com", 465)`.

Gmail requires an **App Password** (16 characters, generated with 2FA enabled) — your normal account password will be rejected.

### 5.7 Backend — `services/mobile_alert_service.py`

```python
registered_device_tokens = set()     # ⚠️ in-memory, lost on every restart
```

`register_push_token(token)` adds to the set. `send_push_notification()` early-returns unless RED, then POSTs a single batched message to `https://exp.host/--/api/v2/push/send` with `to` as the full list of tokens.

### 5.8 Realtime relay — `realtime/server.js`

The entire service:

```js
io.on("connection", socket => console.log("🟢 Client connected:", socket.id));
app.post("/alert", (req, res) => { io.emit("alert", req.body); res.sendStatus(200); });
server.listen(4000);
```

Stateless, unauthenticated, CORS `*`. Any client that can reach port 4000 can inject a fake alert into every dashboard and phone.

### 5.9 Dashboard — Next.js

Dark theme (`#0b0f19` background, `#141b2d` cards, `#1e293b` borders) shared with the mobile app. App Router, all interactive pages are `"use client"`.

| Page | State |
|---|---|
| `/` Overview | **Hybrid.** 8 stat cards and the traffic bar chart are hardcoded. The "Recent Alerts" panel is seeded with 5 fake entries then **prepends real Socket.IO alerts**. |
| `/alerts` | **Live.** Seeded with 3 fake rows, then real alerts stream in. Client-side Acknowledge toggle (not persisted). Search box and Reset Filters are non-functional. |
| `/live-feed` | **Live-ish.** "Start AI Stream" toggles an `<img src="http://127.0.0.1:8001/video_feed">`. The "Add Face" button opens the real EnrollmentModal. Detections panel, Face DB list, and camera counts are hardcoded. |
| `/visitors` | Mock table (6 rows). EnrollmentModal is wired up. |
| `/vehicles` | Mock table (9 rows). No ANPR backend exists. |
| `/night-out`, `/parcels`, `/reports`, `/settings`, `/users` | "Under construction" placeholders. |

**`EnrollmentModal.jsx` is the only genuinely functional write path in the dashboard.** It builds a `FormData` with `name` + `file` and POSTs to `http://localhost:8000/user/create`, then surfaces success/error inline.

⚠️ **Both `page.js` and `alerts/page.js` call `io("http://localhost:4000")` at module scope** — outside the component. Two separate sockets are opened at import, and `page.js` never calls `socket.off("alert")` on unmount, so listeners accumulate across navigations.

⚠️ `dashboard/AGENTS.md` carries an important warning: this is Next.js **16**, which has breaking changes vs. earlier versions. Consult `node_modules/next/dist/docs/` before writing new Next.js code.

### 5.10 Mobile — Expo guard app

Two screens.

**`app/(tabs)/index.tsx`** (~700 lines) — the guard dashboard:

- On mount: fetches `GET /api/stats` (pull-to-refresh re-fetches), requests notification permission, retrieves the Expo push token, and registers it via `POST /api/alerts/register-token`.
- Subscribes to `socket.on('alert')` and prepends live alerts.
- Renders an **outpass approval** UI — approve/deny with haptics — but the three outpasses are **local mock state** with no backend. Approvals go nowhere.
- Theme toggle persisted via `contexts/app-theme.tsx` → AsyncStorage.

**`app/scanner.tsx`** — the QR flow, fully real:

- `expo-camera` `CameraView` restricted to `barcodeTypes: ['qr']`.
- Rejects any payload not prefixed `VISITOR:`; strips the prefix to get the UUID.
- State machine `IDLE → VALIDATING → VALID | EXPIRED | INVALID`, with a 3-second auto-reset on failure and haptic feedback at each transition. The scan-box border colour reflects state.
- On VALID, shows the visitor's name and a **Check out visitor** button → `POST /api/visitor/checkout/{qr}`.

⚠️ `BACKEND_IP = '10.0.77.135'` is hardcoded in **both** files and must be changed to your machine's LAN IP (`ipconfig getifaddr en0` on macOS) before the app can reach anything.

⚠️ The scanner sends the bare UUID to the validate endpoint, but the database stores `qr_code` as the **full** `VISITOR:<uuid>` string. See [§13](#13-known-issues-bugs--gotchas) — this looks like a real bug.

---

## 6. Database schema

⚠️ **There is no migration system and no schema file in the repo.** The tables must be created by hand. The DDL below is reconstructed from the raw SQL in `app/api/*.py`, `app/services/decision_engine.py`, `app/models/visitor.py`, and `seed_db.py`.

```sql
-- Database
CREATE DATABASE uwsd;
\c uwsd

-- Extension (this is why pgvector/ is vendored in the repo)
CREATE EXTENSION IF NOT EXISTS vector;

-- Permanent members → GREEN
CREATE TABLE public.users (
    id         UUID PRIMARY KEY,
    name       TEXT NOT NULL,
    embedding  vector(512)          -- InsightFace buffalo_l output dimension
);

-- Temporary guests → YELLOW
CREATE SCHEMA IF NOT EXISTS visitor;

CREATE TABLE visitor.visitors (
    id          UUID PRIMARY KEY,
    name        TEXT,
    phone       TEXT,
    embedding   vector(512),
    qr_code     TEXT UNIQUE,        -- stored as 'VISITOR:<uuid>'
    valid_from  TIMESTAMP,
    valid_to    TIMESTAMP,
    checked_in  BOOLEAN DEFAULT FALSE,   -- declared but never written
    checked_out BOOLEAN DEFAULT FALSE,
    created_at  TIMESTAMP DEFAULT NOW()
);

-- Strongly recommended once you have more than a few hundred rows.
-- vector_cosine_ops matches the <=> operator used by decision_engine.
CREATE INDEX ON public.users
    USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON visitor.visitors
    USING hnsw (embedding vector_cosine_ops);
```

### Notes

- **Embedding dimension is 512** for InsightFace `buffalo_l` (ArcFace R100). If you swap models, the column type must change to match or inserts will fail.
- Embeddings are inserted as **stringified Python lists** cast in SQL: `CAST(:embedding AS vector)` with the parameter bound to `str([0.1, 0.2, ...])`. It works because pgvector's text input format `[a,b,c]` happens to match Python's list repr.
- **No index exists by default**, so every classification is a sequential scan. Fine for a demo with 3 faces; add the HNSW indexes above before any real load.
- The `Visitor` SQLAlchemy model in `app/models/visitor.py` is **declarative only** — no `Base.metadata.create_all()` is ever called, and every query in the codebase is raw `text()` SQL. The model also **omits the `embedding` column**, so it could not round-trip a real row anyway.
- **No alerts table.** Recognition events are broadcast and forgotten. Refresh the dashboard and your alert history is gone. This is the single biggest missing piece for anything beyond a demo.
- Nothing exists for vehicles, parcels, night-out passes, or outpasses despite the UI showing them.

---

## 7. Complete API reference

### FastAPI — `http://localhost:8000`

Interactive docs are available at `http://localhost:8000/docs` once running.

---

#### `POST /user/create`

Enrol a permanent member. **No `/api` prefix.**

- **Content-Type:** `multipart/form-data`
- **Fields:** `name` (string, form field), `file` (image file)

```bash
curl -X POST http://localhost:8000/user/create \
  -F "name=Roshan Nair" \
  -F "file=@enrollments/Roshan Nair.jpg"
```

| Response | Condition |
|---|---|
| `{"message": "User added"}` | success |
| `{"error": "File must be an image"}` | content-type doesn't start with `image/` |
| `{"error": "Invalid image"}` | OpenCV could not decode the bytes |
| `{"error": "No face detected"}` | InsightFace found no face |
| `{"error": "Database error: ..."}` | insert failed (rolled back) |

⚠️ Always returns **HTTP 200**, even on error — clients must inspect the body. `EnrollmentModal` checks `response.ok`, which is therefore always true; it only surfaces errors because it also reads `data.error`.

---

#### `POST /api/recognize_embedding` ★

The hot path. Called by the camera loop.

```jsonc
// Request
{ "embedding": [0.0123, -0.0456, ...] }   // 512 floats
```

```jsonc
// Response
{ "status": "GREEN", "identity": "Roshan Nair", "confidence": 0.62, "bbox": [0,0,100,100] }
{ "status": "YELLOW", "identity": "Ramesh Sharma", "confidence": 0.51, "bbox": [0,0,100,100] }
{ "status": "RED", "confidence": 0, "bbox": [0,0,100,100] }   // note: no "identity" key
```

Side effects, in order: POST to `http://localhost:4000/alert` (1s timeout, failures swallowed) → `send_email_alert()` → `send_push_notification()`. The latter two no-op unless status is RED.

⚠️ `bbox` is a hardcoded placeholder `[0, 0, 100, 100]` on this endpoint — the caller already knows the real box.

---

#### `POST /api/recognize`

Same as above but accepts a **raw image upload** instead of a precomputed embedding; the server extracts the embedding itself and returns the **real** bbox. Slower (server-side inference) and effectively legacy — the camera scripts use the embedding endpoint.

```bash
curl -X POST http://localhost:8000/api/recognize -F "file=@face.jpg"
```

Returns `{"status": "no_face_detected"}` if no face is found.

---

#### `POST /api/visitor/create`

Register a visitor and mint a 2-hour QR pass.

⚠️ **Parameter binding gotcha.** The handler signature is `create_visitor(name: str, phone: str, file: UploadFile = File(...))`. Because `name` and `phone` are plain `str` with no `Form(...)` annotation, FastAPI treats them as **query parameters**, not form fields:

```bash
curl -X POST "http://localhost:8000/api/visitor/create?name=Ramesh&phone=9876543210" \
  -F "file=@visitor.jpg"
```

```jsonc
// Response
{
  "visitor_id": "3f2b...-uuid",
  "qr_code": "iVBORw0KGgoAAAANSUhEUg...",   // base64 PNG of the QR image
  "valid_till": "2026-08-20T14:30:00"
}
```

The QR encodes the string `VISITOR:<visitor_id>`, and that same full string is what lands in the `qr_code` column.

There is **no UI anywhere that calls this endpoint** — visitors currently have to be created via curl or the Swagger docs.

---

#### `GET /api/visitor/validate/{qr_code}`

```jsonc
{ "status": "VALID", "name": "Ramesh Sharma" }   // within window, not checked out
{ "status": "EXPIRED" }                          // valid_to < now  OR  checked_out = true
{ "status": "INVALID" }                          // no such qr_code
```

Compares against `datetime.utcnow()`.

---

#### `POST /api/visitor/checkout/{qr_code}`

Sets `checked_out = TRUE`. Always returns `{"message": "Visitor checked out"}` — **even if the QR code doesn't exist**, since the `UPDATE` affects zero rows silently.

---

#### `GET /api/stats`

Consumed by the mobile dashboard.

```jsonc
{
  "visitors": 12,           // total (legacy alias)
  "total_visitors": 12,
  "active_on_campus": 3,    // checked_out = FALSE AND valid_to > NOW()
  "entries_today": 5        // created_at::date = CURRENT_DATE
}
```

⚠️ These count **visitors only** — permanent users are not included in any statistic.

---

#### `POST /api/alerts/register-token`

```jsonc
// Request
{ "token": "ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]" }
// Response
{ "message": "Token registered successfully" }
```

Stored in an in-memory `set` — cleared on every backend restart, so the mobile app must be relaunched (or pull-to-refresh triggered) to re-register.

---

### Realtime relay — `http://localhost:4000`

#### `POST /alert`

Accepts **any** JSON body and re-emits it verbatim as a Socket.IO `alert` event to every connected client. Returns `200`. No auth, no schema validation.

#### Socket.IO event: `alert`

```jsonc
{ "status": "RED" | "YELLOW" | "GREEN", "identity": "Name" | undefined, "confidence": 0.62, "bbox": [x1,y1,x2,y2] }
```

Test it without the camera:

```bash
curl -X POST http://localhost:4000/alert \
  -H "Content-Type: application/json" \
  -d '{"status":"RED","identity":"Test Intruder","confidence":0.0}'
```

Every dashboard and phone will light up immediately. This is the fastest way to demo the alerting path.

---

### MJPEG stream — `http://127.0.0.1:8001`

#### `GET /video_feed`

`multipart/x-mixed-replace; boundary=frame` — an endless MJPEG stream of annotated frames. Embed directly in an `<img>`.

---

## 8. End-to-end flows

### 8.1 Recognition (the main loop)

```
1.  camera_stream.py reads a frame from the webcam
2.  InsightFace detects N faces → bboxes + 512-d embeddings
3.  CentroidTracker assigns/maintains stable integer IDs
4.  For each tracked ID, if >3s since last call:
5.      POST /api/recognize_embedding  {embedding: [...]}
6.      FastAPI → decision_engine.classify_face()
7.          nearest neighbour in public.users  (pgvector cosine)
8.          similarity > 0.3 ? → GREEN, done
9.          nearest neighbour in visitor.visitors
10.         similarity > 0.3 ? → YELLOW, done
11.         otherwise → RED
12.     POST http://localhost:4000/alert  (fire and forget, 1s timeout)
13.         Socket.IO emit 'alert' → dashboard + mobile update instantly
14.     if RED:  SMTP email  +  Expo push notification   (blocking!)
15.     return the decision JSON
16. camera loop updates identity_map[id], recolours the box
17. if RED and >5s since last sound for this ID → afplay Sosumi.aiff
```

**Latency note:** steps 14 and 15 are synchronous. A RED verdict makes the camera's HTTP call wait on an SMTP handshake — but the camera's client timeout is only 1 second, so it gives up and the response is discarded. The email still sends; the camera just never sees the result. This is why RED labels can feel sticky or laggy.

### 8.2 Enrolling a known user

**Via the dashboard (interactive):**

```
Live Feed or Visitors page → "Add Face" → EnrollmentModal
  → type name, pick a JPEG/PNG
  → POST multipart to :8000/user/create
  → OpenCV decode → InsightFace embedding (largest face)
  → INSERT INTO public.users (uuid4, name, vector)
  → green "Successfully Enrolled!", modal auto-closes after 2s
```

**Via bulk seeding (recommended for setup):**

```bash
# Drop photos into enrollments/, named exactly as the person should appear
#   enrollments/Roshan Nair.jpg  →  user "Roshan Nair"
python seed_db.py
```

`seed_db.py` walks the folder, skips unreadable files and faceless images, inserts each one, and commits at the end. **It does not deduplicate** — running it twice creates duplicate rows for the same person.

### 8.3 Visitor pass lifecycle

```
Reception (curl / Swagger only — no UI):
  POST /api/visitor/create?name=X&phone=Y  + face photo
    → uuid4 generated
    → face embedding stored (so the camera can also YELLOW-match them)
    → qr payload "VISITOR:<uuid>" rendered to PNG, returned as base64
    → valid_from = utcnow, valid_to = +2 hours
  Print or message the QR to the visitor

Gate (mobile app):
  Guard opens Scanner → points at QR
    → payload must start with "VISITOR:"  (else INVALID + error haptic)
    → GET /api/visitor/validate/{uuid}
    → VALID   → green card, name shown, success haptic  → admit
    → EXPIRED → red "Pass expired / DENY ENTRY"
    → INVALID → red "Unauthorized pass / DENY ENTRY"

Exit:
  Guard rescans → "Check out visitor"
    → POST /api/visitor/checkout/{uuid}
    → checked_out = true; all future validations return EXPIRED
```

### 8.4 Alert fan-out

One recognition event reaches up to **five** destinations:

| Destination | Trigger | Transport | Persisted? |
|---|---|---|---|
| Dashboard alert list | any status | Socket.IO | ❌ in React state only |
| Mobile alert list | any status | Socket.IO | ❌ in React state only |
| Desktop sound | RED | `afplay` (macOS only) | ❌ |
| Email inbox | RED | Gmail SMTP SSL | ✅ (in your inbox) |
| Phone push notification | RED | Expo Push API | ✅ (OS notification tray) |

⚠️ **No server-side deduplication.** A stranger standing in frame generates a RED every 3 seconds → an email and a push **every 3 seconds**. The 5-second cooldown in `camera_stream.py` only mutes the *local sound*. Expect an inbox flood during a long demo.

---

## 9. Setup from scratch

### 9.1 Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.9–3.11 | InsightFace/ONNX are fussy above 3.11 |
| PostgreSQL 14+ | with the `vector` extension installed |
| Node.js 18+ and npm | dashboard + realtime |
| A webcam | built-in is fine |
| Expo Go app | optional, for the mobile app on a physical phone |
| macOS | only for the `afplay` alert sound — everything else is cross-platform |

### 9.2 PostgreSQL + pgvector

Install the extension (choose one):

```bash
# macOS, Homebrew Postgres
brew install pgvector

# From the vendored source in this repo
cd pgvector && make && make install
```

Then create the schema:

```bash
createdb uwsd
psql uwsd -f schema.sql     # use the DDL from §6
```

Verify:

```bash
psql uwsd -c "SELECT extname FROM pg_extension WHERE extname='vector';"
```

The default connection string in `app/db/session.py` is `postgresql+asyncpg://localhost/uwsd` — no user, no password, trusting local socket auth. Adjust if your Postgres requires credentials.

### 9.3 Python environment

```bash
conda create -n delhack python=3.11 && conda activate delhack
# or: python -m venv .venv && source .venv/bin/activate

pip install -r requirements.txt

# ⚠️ requirements.txt is INCOMPLETE — these are also needed:
pip install python-multipart requests scipy
# python-multipart : required by FastAPI for UploadFile / Form
# requests         : used by recognition.py, mobile_alert_service.py, camera_stream.py
# scipy            : used by app/utils/tracker.py (CentroidTracker)
```

The first run downloads the InsightFace `buffalo_l` model pack (~300 MB) into `~/.insightface/models/`. Be patient and be online.

### 9.4 Environment file

Create `.env` in the repository root (it is gitignored):

```bash
# Gmail App Password — NOT your account password.
# Generate at: Google Account → Security → 2-Step Verification → App passwords
SMTP_EMAIL=your-alert-address@gmail.com
SMTP_PASSWORD=abcdefghijklmnop

# Currently ignored — session.py hardcodes the URL. See §13.
# DATABASE_URL=postgresql+asyncpg://user:pass@localhost/uwsd
```

Sanity-check it end to end:

```bash
python test_email.py     # should land a RED alert email in your inbox
python test_db.py        # should print a visitor row (or None if the table is empty)
```

### 9.5 Node dependencies

```bash
cd realtime  && npm install && cd ..
cd dashboard && npm install && cd ..
cd mobile    && npm install && cd ..
```

### 9.6 Seed some faces

```bash
# enrollments/ already contains 3 sample photos
python seed_db.py
```

### 9.7 Point the mobile app at your machine

```bash
ipconfig getifaddr en0     # macOS Wi-Fi; use `ip addr` on Linux
```

Replace `10.0.77.135` in **both**:

- `mobile/app/(tabs)/index.tsx` (line 23)
- `mobile/app/scanner.tsx` (line 12)

The phone and the laptop must be on the same Wi-Fi network, and macOS firewall must allow inbound connections on ports 8000 and 4000.

---

## 10. Running the system

Five processes, five terminals, in this order.

```bash
# ── Terminal 1 — Realtime relay ─────────────────────────────
cd realtime && node server.js
#  → 🔥 Realtime server running on http://localhost:4000

# ── Terminal 2 — Web dashboard ──────────────────────────────
cd dashboard && npm run dev
#  → open http://localhost:3000

# ── Terminal 3 — FastAPI backend ────────────────────────────
conda activate delhack
uvicorn app.main:app --reload
#  → INFO: Uvicorn running on http://127.0.0.1:8000
#  (first start is slow — InsightFace model load)

# ── Terminal 4 — Mobile app (optional) ──────────────────────
cd mobile && npx expo start
#  → scan the QR with Expo Go

# ── Terminal 5 — Vision. Pick ONE: ──────────────────────────
conda activate delhack
python camera_stream.py     # OpenCV window (RUN_GUIDE demo mode)
#   ...or...
python stream_server.py     # MJPEG at :8001 for the dashboard Live Feed
```

**Order matters** for a clean demo: the relay must be up before the backend tries to post alerts, and the backend must be up before the camera starts firing.

### The demo script

1. Dashboard on one half of the screen, camera window (or Live Feed page) on the other.
2. Step into frame as an enrolled person → **green box**, name and confidence overlaid → the dashboard's Recent Alerts panel updates instantly.
3. Have an unenrolled person step in (or hold up a photo on a phone) → **red box**, Sosumi alert sound, dashboard flags CRITICAL, the phone buzzes with a push notification, and the alert email arrives in the inbox.
4. Show the visitor QR flow: create a pass via `/docs`, display the QR, scan it in the mobile app → green ACTIVE PASS → tap Check out → rescan → **Pass expired / DENY ENTRY**.

**Backup plan** if the camera misbehaves on stage — fire alerts by hand:

```bash
curl -X POST http://localhost:4000/alert -H "Content-Type: application/json" \
  -d '{"status":"RED","identity":null,"confidence":0}'
```

---

## 11. Configuration & ports

| Port | Process | Command |
|---|---|---|
| 3000 | Next.js dashboard | `npm run dev` in `dashboard/` |
| 4000 | Socket.IO relay | `node server.js` in `realtime/` |
| 8000 | FastAPI backend | `uvicorn app.main:app --reload` |
| 8001 | MJPEG stream | `python stream_server.py` |
| 5432 | PostgreSQL | system service |
| 8081 | Expo dev server | `npx expo start` |

### Every hardcoded value, and where it lives

| Value | File | Line-ish | Should be |
|---|---|---|---|
| `postgresql+asyncpg://localhost/uwsd` | `app/db/session.py` | 4 | `os.getenv("DATABASE_URL")` |
| `THRESHOLD = 0.3` | `app/services/decision_engine.py` | 3 | env var; raise to ~0.5 |
| `http://localhost:4000/alert` | `app/api/recognition.py` | ×2 | env var |
| `smtp.gmail.com` / `465` | `app/services/email_service.py` | — | env vars |
| `https://exp.host/--/api/v2/push/send` | `app/services/mobile_alert_service.py` | — | fine (it's the vendor endpoint) |
| `INTERVAL = 3`, `ALERT_COOLDOWN = 5` | `camera_stream.py` | 20–21 | config |
| `det_size=(320,320)` vs `(640,640)` | camera scripts vs `face_service.py` | — | unify |
| `http://localhost:8000/user/create` | `dashboard/components/EnrollmentModal.jsx` | — | `NEXT_PUBLIC_API_URL` |
| `io("http://localhost:4000")` | `dashboard/app/page.js`, `alerts/page.js` | module scope | `NEXT_PUBLIC_SOCKET_URL` |
| `http://127.0.0.1:8001/video_feed` | `dashboard/app/live-feed/page.js` | — | env var |
| `BACKEND_IP = '10.0.77.135'` | `mobile/app/(tabs)/index.tsx`, `mobile/app/scanner.tsx` | 23 / 12 | `app.json` → `extra` |

### Environment variables actually read

Only two, both in `email_service.py`:

- `SMTP_EMAIL`
- `SMTP_PASSWORD`

`DATABASE_URL` is documented in `.env` but **never read** by any code.

---

## 12. Real vs. mocked — honest inventory

Useful when demoing, and essential when picking up the project.

### ✅ Fully functional

- Face detection, embedding extraction, and multi-face tracking with stable IDs
- pgvector nearest-neighbour search and GREEN/YELLOW/RED classification
- Real-time alert fan-out to dashboard and mobile via Socket.IO
- Gmail email alerts on RED
- Expo push notifications on RED
- Face enrolment via the dashboard modal (`POST /user/create`)
- Bulk face enrolment via `seed_db.py`
- Visitor creation with QR generation (API only)
- QR scan → validate → checkout in the mobile app
- Live MJPEG stream with annotated boxes into the dashboard
- Visitor statistics endpoint feeding the mobile dashboard
- Persisted light/dark theme in the mobile app

### ⚠️ Partly real

| Feature | Real part | Mock part |
|---|---|---|
| Dashboard Overview | live alert stream | all 8 stat cards, traffic chart, threat level |
| Dashboard Alerts | live alert stream, Acknowledge toggle | 3 seed rows, search, filters; nothing persists |
| Dashboard Live Feed | MJPEG stream, Add Face | Detections panel, Face DB list, camera counts |
| Mobile Dashboard | live alerts, live `/api/stats` | outpass list + approve/deny (local state only) |
| Visitors page | EnrollmentModal | the entire table |

### ❌ Pure mockup — no backend at all

- Vehicles / ANPR (`plate_service.py` exists but is never imported, and `easyocr` isn't even in `requirements.txt`)
- Parcels
- Night-Out passes
- Outpass approvals (mobile)
- Reports
- Settings
- Users management
- Authentication and login of any kind
- The sidebar's "Vikram Singh — Guard, On Duty" identity
- The TopBar clock (a static string) and its notification badge counts

---

## 13. Known issues, bugs & gotchas

Ordered roughly by severity.

### 🔴 Critical

1. **No authentication anywhere.** Every endpoint is open. Anyone on the network can enrol a face as an authorised user (`POST /user/create`), check visitors out, or inject fake alerts into every screen via `POST :4000/alert`.

2. **`THRESHOLD = 0.3` produces false GREENs.** Well below the safe range for ArcFace embeddings. A stranger can be admitted as a known user. Raise to ~0.45–0.55 and validate against your own enrolment set before trusting any verdict.

3. **QR validation likely never matches.** `visitor.py` stores `qr_code = "VISITOR:<uuid>"`, but `scanner.tsx` strips the prefix (`data.replace('VISITOR:', '')`) and sends the bare UUID to `/api/visitor/validate/{qr_code}`, which compares it against the full stored string. Every scan should return `INVALID`. **Fix one side:** either store the bare UUID, or stop stripping the prefix in the scanner.

4. **RED alert spam.** No server-side dedupe or cooldown. Any unknown face in frame triggers an email *and* a push every 3 seconds for as long as they stand there.

5. **Blocking I/O inside async endpoints.** `requests.post` (sync), `smtplib` (sync), and the Expo push call all run on the event loop thread inside `async def` handlers. Under any concurrency the whole API stalls. Use `httpx.AsyncClient`, `aiosmtplib`, or `BackgroundTasks`.

6. **Alerts are never persisted.** No alerts table, no log file. Refresh the browser and the incident history is gone. There is no audit trail for a security system.

### 🟠 High

7. **`requirements.txt` is incomplete.** Missing `python-multipart` (FastAPI hard-fails on `UploadFile`/`Form` without it), `requests`, and `scipy`. `easyocr` is imported by the dead `plate_service.py` and is also absent.

8. **`CORSMiddleware` with `allow_origins=["*"]` and `allow_credentials=True`** is an invalid combination per the CORS spec; browsers reject credentialed requests against a wildcard origin. Harmless today (no cookies used), a trap later.

9. **Push tokens live in an in-memory `set`.** Every backend restart silently drops every registered device. Persist them.

10. **All errors return HTTP 200** with an `{"error": ...}` body. Clients can't use status codes. `POST /api/visitor/checkout/{qr}` reports success even for a nonexistent QR code.

11. **`DATABASE_URL` is hardcoded** in `session.py` while `.env` documents it as configurable. The comment in `.env` literally says "Update `app/db/session.py` to use this variable if needed."

12. **Timezone mismatch.** `valid_from`/`valid_to` are written with Python's naive `datetime.utcnow()`; `created_at` defaults to Postgres `NOW()` (server timezone); `/api/stats` compares against `NOW()` and `CURRENT_DATE`. If your Postgres isn't running in UTC, pass expiry and "entries today" will be wrong by the offset. Use `TIMESTAMPTZ` and timezone-aware datetimes.

13. **Two conflicting camera entry points.** `RUN_GUIDE.md` says run `camera_stream.py`; the dashboard Live Feed page requires `stream_server.py` on port 8001. They can't share the webcam. The Live Feed page's own empty-state hint contradicts the run guide.

### 🟡 Medium

14. **No database migrations and no committed schema.** A new contributor cannot create the tables without reverse-engineering the raw SQL. (§6 of this document is that reverse-engineering — consider committing it as `schema.sql`.)

15. **No vector index.** Every classification is a sequential scan over the whole table. Add HNSW indexes (§6).

16. **RED responses omit `identity`,** so alert emails read `Identity: None` and the dashboard falls back to placeholder text.

17. **Socket.IO clients created at module scope** in `dashboard/app/page.js` and `alerts/page.js` — two connections instead of one, and `page.js` never cleans up its listener, so handlers stack across client-side navigations.

18. **`app/services/matcher.py` is dead code** — superseded by `decision_engine.py`, and it contains an unused `query` variable shadowed by the inline SQL below it.

19. ~~**`app/services/plate_service.py` is dead code**~~ — **fixed:** plate recognition is implemented (photo + video, Indian plate rules, `vehicle.*` tables) and the Vehicles page uses real data. See README → Vehicle number-plate recognition.

20. **`app/schemas/visitor.py`'s `VisitorCreateRequest` is never used**, which is exactly why `name`/`phone` end up as query parameters on `/api/visitor/create`.

21. **`app/models/visitor.py` is orphaned** — declared but never used for queries, `create_all()` is never called, and it's missing the `embedding` column.

22. **`checked_in` is never set.** The column exists; nothing writes to it.

23. **Detector settings differ between paths** — 640×640 in `face_service.py` (server-side) vs 320×320 in the camera scripts. Same person, different detection quality depending on the route.

24. **`utils/sound.py` is macOS-only** (`afplay` + `/System/Library/Sounds/Sosumi.aiff`). Silently does nothing on Linux/Windows.

25. **`pgvector/` is committed as a git gitlink** (mode `160000`) with **no `.gitmodules`**. A fresh `git clone` produces an empty `pgvector/` directory that `git submodule update` cannot populate. Either add the submodule properly or drop it and document `brew install pgvector`.

26. **Compiled artifacts in the tree** — `pgvector/**/*.o` and `vector.so` are checked in alongside source.

### 🔵 Low

27. `dashboard/app/layout.js` still carries the create-next-app default metadata: *"Create Next App / Generated by create next app"*.
28. `index.html` at the repository root is a superseded standalone dashboard, still referencing `localhost:4000`.
29. `git check.txt` is a 2-byte scratch file.
30. `.DS_Store` files are committed in several directories despite being gitignored (added before the ignore rule).
31. `seed_db.py` has no dedupe — re-running duplicates every enrolment.
32. `test_db_insert.py` posts a blank black image, so it exercises only the "No face detected" path.
33. The mobile app's `modal.tsx` and several `components/` files are unused Expo template scaffolding.
34. Dashboard sidebar shows a hardcoded badge of `3` on Alerts regardless of actual state.

---

## 14. Improvement roadmap

Sequenced so that each phase is independently shippable.

### Phase 1 — Make it correct (a day)

- [x] Fix the QR prefix mismatch (issue #3) — the API accepts both forms (`_normalize_qr` in `app/api/visitor.py`)
- [ ] Raise `THRESHOLD` and validate against a real enrolment set (#2)
- [ ] Add `python-multipart`, `requests`, `scipy` to `requirements.txt` (#7)
- [ ] Commit `schema.sql` with the DDL from §6, plus the HNSW indexes (#14, #15)
- [ ] Include `identity: null` explicitly in RED responses (#16)
- [ ] Return proper HTTP status codes — 400/404/500 with `HTTPException` (#10)
- [x] Delete `matcher.py`, `git check.txt`, root `index.html` (#18, #29); `plate_service.py` implemented instead (#19)

### Phase 2 — Make it configurable (a day)

- [ ] Introduce `app/config.py` using `pydantic-settings`; move every constant from §11 into it
- [ ] Read `DATABASE_URL` from the environment (#11)
- [ ] Add `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_SOCKET_URL` to the dashboard
- [ ] Move `BACKEND_IP` into `mobile/app.json` → `expo.extra`, read via `expo-constants`
- [ ] Commit a `.env.example` template (the `.gitignore` already whitelists it)

### Phase 3 — Make it durable (2–3 days)

- [ ] Add an `alerts` table; persist every recognition event with timestamp, status, identity, confidence, camera ID
- [ ] Back the dashboard alert log with `GET /api/alerts?since=...` instead of ephemeral React state
- [ ] Persist push tokens in Postgres (#9)
- [ ] Add Alembic migrations
- [ ] Add server-side alert dedupe: suppress repeat notifications for the same identity/track within N minutes (#4)
- [ ] Move email and push dispatch into FastAPI `BackgroundTasks`; switch to `httpx.AsyncClient` and `aiosmtplib` (#5)

### Phase 4 — Make it safe (3–5 days)

- [ ] JWT or session auth on the API; roles for `guard` vs `admin`
- [ ] Protect `POST /user/create`, `/visitor/create`, `/checkout` behind admin/guard roles
- [ ] Shared-secret header on `POST :4000/alert` so only the backend can inject alerts (#1)
- [ ] Environment-driven CORS allow-list; drop the wildcard (#8)
- [ ] Real login screens on dashboard and mobile, replacing the hardcoded guard identity
- [ ] Rate-limit the enrolment endpoints
- [ ] Rotate the SMTP app password and confirm `.env` has never been committed

### Phase 5 — Fill in the product (ongoing)

- [ ] A reception UI for `POST /api/visitor/create` — the QR flow currently has no front end at all
- [ ] Wire the Overview stat cards to real aggregates
- [ ] Outpass / night-out: schema, endpoints, and mobile approve/deny persistence
- [ ] Parcels: schema, endpoints, dashboard page
- [ ] Vehicles/ANPR: revive `plate_service.py`, add a `vehicles` table, wire the dashboard page
- [ ] Reports: scheduled CSV/PDF export from the alerts table
- [ ] Multi-camera support (camera ID in the alert payload — the dashboard already displays a `camera` field it invents client-side)

### Phase 6 — Operations

- [ ] `docker-compose.yml` for Postgres + backend + relay + dashboard, collapsing the 5-terminal ritual
- [ ] Structured logging (`structlog`) replacing `print()`
- [ ] `/health` endpoints on backend and relay
- [ ] `pytest` suite; promote the four `test_*.py` scratch scripts into real tests
- [ ] CI: ruff + mypy + pytest + `next lint` + `expo lint`
- [ ] Unify the two camera scripts into one module with a `--display` / `--serve` flag (#13)

---

## 15. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `RuntimeError: Form data requires "python-multipart"` | missing dependency | `pip install python-multipart` |
| `ModuleNotFoundError: scipy` | missing dependency | `pip install scipy` |
| Backend takes minutes to start | InsightFace downloading `buffalo_l` (~300 MB) | wait; it's cached in `~/.insightface/models/` afterwards |
| `type "vector" does not exist` | extension not installed in this database | `psql uwsd -c 'CREATE EXTENSION vector;'` |
| Every face comes back RED | tables empty, or embedding dimension mismatch | run `python seed_db.py`; confirm the column is `vector(512)` |
| Wrong people come back GREEN | `THRESHOLD` too low | raise it in `decision_engine.py` |
| Dashboard shows no live alerts | relay not running, or started after the backend | start `realtime/server.js`, then test with the curl in §7 |
| Live Feed shows a broken image | `stream_server.py` isn't running | start it (and stop `camera_stream.py` — they share the webcam) |
| Mobile app shows no stats / no alerts | `BACKEND_IP` wrong, different Wi-Fi, or firewall | re-check `ipconfig getifaddr en0`; update both mobile files |
| Every QR scan says "Unauthorized pass" | the prefix mismatch, issue #3 | see §13 |
| No alert email arrives | using the account password instead of an App Password, or `.env` not loaded | run `python test_email.py` to isolate |
| Push notifications never arrive | tokens dropped on backend restart; or running in a simulator | relaunch the app to re-register; push requires a physical device |
| Camera window opens black | another process holds the webcam, or OS camera permission denied | close the other process; grant Terminal camera access |
| `pgvector/` is empty after cloning | it's a gitlink with no `.gitmodules` | `brew install pgvector` instead, or clone pgvector manually |
| Duplicate names in the Face DB | `seed_db.py` re-run | delete rows manually; the script has no dedupe |

---

## 16. Glossary

| Term | Meaning |
|---|---|
| **UWSD** | The project's product name (used in the API title, dashboard header, and email subjects) |
| **Embedding** | A 512-dimensional float vector encoding a face's identity. Same person → nearby vectors. |
| **pgvector** | PostgreSQL extension adding a `vector` column type and distance operators |
| **`<=>`** | pgvector's cosine *distance* operator. Similarity = `1 - distance`. |
| **HNSW** | Hierarchical Navigable Small World — the approximate nearest-neighbour index pgvector offers |
| **InsightFace / `buffalo_l`** | The face analysis library and its default model pack (RetinaFace detector + ArcFace R100 recogniser) |
| **CentroidTracker** | The lightweight tracker that assigns persistent IDs to faces across frames |
| **GREEN / YELLOW / RED** | Known user / registered visitor / unknown — the three classification outcomes |
| **Outpass** | Permission for a resident student to leave campus (mobile UI exists; no backend) |
| **Night-Out** | An overnight absence pass (UI placeholder only) |
| **ANPR** | Automatic Number Plate Recognition — the intended purpose of the dead `plate_service.py` |
| **Expo Push Token** | `ExponentPushToken[...]` — the per-device address for Expo's push service |
| **MJPEG** | Motion JPEG — a stream of JPEGs over one HTTP response, embeddable in an `<img>` |

---

## 17. Explain it like I'm new here

Imagine a security guard with a perfect memory for faces.

**The eye.** A webcam watches the entrance. Software finds every face in the picture and turns each one into a list of 512 numbers — a mathematical fingerprint. Two photos of the same person produce very similar number lists; two different people produce very different ones.

**The memory.** A database holds those fingerprints for everyone the system is supposed to know: students and staff in one list, expected visitors in another. When a new face appears, the database is asked "which stored fingerprint is closest to this one, and how close is it?"

**The judgement.** If the closest match is a staff member and it's close enough → **green**, all good. If it's a registered visitor → **yellow**, expected but temporary. If nothing is close enough → **red**, we don't know this person.

**The alarm.** The verdict is instantly shoved through a small relay server whose only job is shouting. Everything listening — the wall dashboard, the guard's phone — updates within a fraction of a second. For a red verdict it goes further: a laptop chime, an email, and a push notification to every registered phone.

**The visitor pass.** Guests get a QR code on their phone, valid for two hours. A guard scans it with the app: green means let them in, red means turn them away. When they leave, the guard taps "check out" and that QR is dead forever.

**Where the seams show.** It's a hackathon build. Nobody has to log in. Several dashboard pages are beautiful screenshots with fake numbers behind them — vehicles, parcels, reports. Alerts vanish when you refresh the page because they're never written down. The match threshold is set loose enough that it might wave a stranger through. All of that is fixable, and §14 lays out the order to fix it in.

---

*Generated from a full read of the `delhack` repository at commit `bc8c097` (`main`).*
