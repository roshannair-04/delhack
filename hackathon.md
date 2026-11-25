# Delhack Codebase Architecture Guide

## 1) High-Level Overview

### What is this project?
This is a multi-app campus security system that combines:
- AI face recognition from camera feeds
- Real-time security alert broadcasting
- A web monitoring dashboard
- A mobile guard app with QR validation for visitors
- Email and push notifications for critical incidents

### What problem does it solve?
It centralizes detection and response for campus entry/security operations:
- Detect unknown/suspicious people from live camera input
- Classify risk levels (GREEN/YELLOW/RED)
- Notify security staff immediately on web/mobile
- Manage visitor QR pass validation and checkout

### Who are the users?
- **Security guards/operators:** monitor alerts and scan visitor QR codes
- **Admins/enrollment staff:** register known users/faces and manage ops dashboards
- **Institution/campus ops teams:** use stats and incident views for situational awareness

---

## 2) Technical Architecture

### Overall architecture style
This is a **modular monorepo** with separate runtime components (service-oriented), not a strict microservices platform:
- Python FastAPI backend (`app/`)
- Node.js realtime relay (`realtime/`)
- Next.js web frontend (`dashboard/`)
- Expo React Native mobile frontend (`mobile/`)
- Standalone camera processing loops (`camera_stream.py`, `stream_server.py`)

### Key components and interaction

```text
[Camera/Webcam]
   | (OpenCV + InsightFace embedding)
   v
[camera_stream.py] or [stream_server.py -- /video_feed]
   | POST /api/recognize_embedding
   v
[FastAPI app/main.py]
   |--> [decision_engine.py -> PostgreSQL (pgvector similarity)]
   |--> POST /alert
   |        v
   |    [realtime/server.js Socket.IO]
   |        |--> [dashboard clients]
   |        `--> [mobile clients]
   |
   |--> [email_service.py -> SMTP]
   `--> [mobile_alert_service.py -> Expo Push API]

[Dashboard EnrollmentModal] --POST /user/create--> [FastAPI -> public.users]
[Mobile scanner] --validate/checkout--> [FastAPI -> visitor.visitors]
```

### Data flow between components
1. Camera loop computes face embeddings.
2. Backend classifies identity/risk using vector similarity in PostgreSQL.
3. Backend sends alert event to realtime server (`/alert`).
4. Realtime server broadcasts Socket.IO event to dashboard/mobile.
5. Backend may also send RED notifications via SMTP and Expo push.

### External services/APIs/dependencies
- **PostgreSQL + pgvector** for embedding similarity search
- **Expo Push API** for mobile notifications
- **SMTP (Gmail SSL currently)** for email alerts
- **Socket.IO** for realtime event fanout

---

## 3) Project Structure

### Top-level structure (important parts)
- `app/` - FastAPI backend
- `dashboard/` - Next.js web monitoring UI
- `mobile/` - Expo mobile app
- `realtime/` - Express + Socket.IO alert relay
- `camera_stream.py` - local camera recognition loop
- `stream_server.py` - MJPEG stream FastAPI helper
- `requirements.txt` - Python deps
- `RUN_GUIDE.md` - multi-terminal startup order

### Backend (`app/`)
- `main.py` - FastAPI app creation + router mounting + `/user/create`
- `api/recognition.py` - embedding recognition endpoint and alert dispatch
- `api/visitor.py` - visitor create/validate/checkout/stats endpoints
- `api/alerts.py` - mobile push token registration endpoint
- `services/decision_engine.py` - core identity/risk classification logic
- `services/face_service.py` - embedding extraction via InsightFace
- `services/email_service.py` - RED alert email sender
- `services/mobile_alert_service.py` - Expo push sender/token store
- `db/session.py` - async SQLAlchemy engine/session
- `models/visitor.py` - SQLAlchemy visitor model

### Dashboard (`dashboard/`)
- `app/layout.js` - app shell
- `app/page.js` - overview dashboard cards/charts/alerts
- `app/live-feed/page.js` - live feed page
- `app/alerts/page.js` - alerts page
- `components/EnrollmentModal.jsx` - known user face enrollment form
- Several pages are currently placeholder/mock-heavy (`reports`, `settings`, etc.)

### Mobile (`mobile/`)
- `app/_layout.tsx` - root navigation/theme provider setup
- `app/(tabs)/index.tsx` - dashboard home (alerts/stats/outpass UI)
- `app/scanner.tsx` - QR scanner (validate + checkout flow)
- `contexts/app-theme.tsx` - persisted dark/light mode state

### Realtime (`realtime/`)
- `server.js` - Express app with `POST /alert`, emits Socket.IO `alert`

### Entry points
- Backend: `uvicorn app.main:app --reload`
- Realtime: `node realtime/server.js`
- Dashboard: `npm run dev` in `dashboard/`
- Mobile: `npx expo start` in `mobile/`
- Vision loop: `python camera_stream.py`

---

## 4) Workflow & Execution Flow

### Full startup flow
From `RUN_GUIDE.md`, expected order:
1. Start realtime server (`:4000`)
2. Start dashboard (`:3000`)
3. Start FastAPI (`:8000`)
4. Start mobile Expo app
5. Start camera loop (`camera_stream.py`)

### Backend request lifecycle (recognition)
1. `/api/recognize_embedding` receives embedding data.
2. `decision_engine.classify_face()` compares against known users/visitors in DB.
3. Decision is generated (status + identity + confidence).
4. Alert posted to realtime relay (`/alert`).
5. RED alerts can trigger SMTP email + Expo push.
6. API returns classification payload to caller.

### Frontend user flows
- **Dashboard:** subscribes to Socket.IO alerts and updates alert UI in near realtime.
- **Enrollment:** admin submits name + image to `/user/create`, backend stores embedding.
- **Mobile home:** shows stats, alert stream, and outpass approval UI.
- **Mobile scanner:** scans `VISITOR:<uuid>` QR, calls validate endpoint, then optional checkout.

### Background/continuous processes
- Camera recognition loop runs continuously, frame-by-frame.
- Realtime relay keeps persistent socket connections.
- Push notifications are sent when RED events occur.

---

## 5) Key Technologies

- **Python / FastAPI / Uvicorn** - backend API and async request handling
- **SQLAlchemy (async) + asyncpg + pgvector** - DB access + vector similarity queries
- **InsightFace + ONNX Runtime + OpenCV + NumPy** - face embedding generation
- **Node.js + Express + Socket.IO** - realtime alert transport
- **Next.js + React** - web dashboard UI
- **Expo + React Native + expo-camera + expo-notifications** - mobile guard app

### Why these choices likely make sense
- Vector DB search is essential for embedding-based identity matching.
- Socket.IO is practical for realtime multi-client updates.
- FastAPI is quick for ML-adjacent APIs and async I/O.
- Expo speeds up mobile prototyping and device testing.

---

## 6) Important Concepts in This Codebase

- **Layered backend organization:** routers delegate to service modules.
- **Dependency injection:** DB sessions are injected via `Depends(get_db)`.
- **Risk classification model:** distance/threshold-based logic yields GREEN/YELLOW/RED.
- **Event-driven UI updates:** backend -> realtime relay -> socket subscribers.
- **Mixed data sources:** some UI modules are realtime-backed, others still use mock/static data.
- **State management:** frontend uses component/local React state (no centralized global store observed).
- **Authentication/authorization:** no robust auth layer found for critical endpoints.

---

## 7) Setup & Running the Project

### Install dependencies
- Python:
  - `pip install -r requirements.txt`
- Dashboard:
  - `cd dashboard && npm install`
- Realtime:
  - `cd realtime && npm install`
- Mobile:
  - `cd mobile && npm install`

### Run locally
Use multi-terminal workflow:
1. `cd realtime && node server.js`
2. `cd dashboard && npm run dev`
3. `uvicorn app.main:app --reload`
4. `cd mobile && npx expo start`
5. `python camera_stream.py`

### Environment variables required (observed)
- `SMTP_EMAIL`
- `SMTP_PASSWORD`

### Important config caveats
- Mobile backend IP is hardcoded in app files.
- DB URL appears hardcoded in `app/db/session.py` (documented env var exists but not fully wired).

---

## 8) Potential Improvements

### Code quality / maintainability
- Centralize config (IP/URLs/ports/DB) into environment-based settings.
- Replace scattered raw SQL with consistent repository/service abstractions where useful.
- Add stronger typing and shared API contracts between frontend/backend.

### Security concerns
- Add authentication and role-based authorization for admin/critical endpoints.
- Restrict CORS in non-dev environments.
- Persist and protect push tokens in DB instead of in-memory sets.
- Ensure secrets handling is strict (`.env` never committed, rotate leaked credentials).

### Scalability/reliability
- Replace blocking calls in async endpoints (e.g., use async HTTP client instead of sync requests where applicable).
- Introduce queue/retry for alert dispatch (email/push/realtime) to handle transient failures.
- Add structured logging, health checks, and observability dashboards.

### Product/architecture clarity
- Consolidate or clearly separate responsibilities of `camera_stream.py` vs `stream_server.py`.
- Move placeholder/mock-heavy dashboard pages to real API-backed data.
- Add DB migrations (Alembic or equivalent) for reproducible schema management.

### Testing/CI
- Add automated test suite with clear `pytest` entrypoint.
- Add CI pipeline for lint, type checks, tests, and basic integration checks.

---

## 9) Simple Explanation (Beginner-Friendly)

This project is like a smart security assistant for a campus.  
One part watches camera input and turns faces into numeric fingerprints (embeddings).  
The backend compares those fingerprints with known people in a database and decides if the person is safe, unknown, or suspicious.  
When something important happens, it sends an alert to a realtime server.  
The web dashboard and mobile app are listening, so they update almost instantly.  
The mobile app also has a QR scanner to verify visitor passes and mark checkout.  
For serious alerts, the system can send email and mobile push notifications.  
So overall, it helps security teams detect, monitor, and respond quickly from both desktop and phone.  
Some parts are still demo-style (mock data/no auth), so it is functional but not fully production-hardened yet.

---

## Unclear / Missing (Explicit)

- Database migration path/schema bootstrap is not clearly defined in the repo.
- Auth model (users/roles/sessions/tokens) is not implemented for protected operations.
- A few modules appear unused or partially integrated (e.g., some service files and placeholder pages).
- Production deployment topology is not documented beyond local startup steps.


flowchart LR
  Cam[Camera / OpenCV] --> Loop[camera_stream.py]
  Loop --> API[FastAPI /recognize_embedding]
  API --> DE[decision_engine + pgvector]
  DE --> RT[realtime POST /alert]
  RT --> Dash[Dashboard Socket.IO]
  RT --> Mob[Mobile Socket.IO]
  DE --> Mail[Email on RED]
  DE --> Push[Expo push on RED]
