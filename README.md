# UWSD (delhack)

Monorepo for an AI-assisted campus security workflow: live recognition alerts, a web dashboard, a FastAPI backend with visitor QR flows, email notifications on critical events, and an Expo mobile app for guards (dashboard, outpass-style approvals, QR scanning).

## Repository layout

| Path | Role |
|------|------|
| `app/` | FastAPI application (`uvicorn app.main:app`) |
| `app/plugins/` | Responder plugin architecture for alerts (email/push/sound/realtime, plus a reserved drone slot) — see below |
| `dashboard/` | Next.js monitoring UI |
| `realtime/` | Socket.IO server; relays `alert` events to clients |
| `mobile/` | Expo (React Native) guard app |
| `camera_stream.py` | Vision / camera loop (see run guide) |
| `stream_server.py` | Optional streaming helper |
| `demo_plate.py` | Command-line demo for number-plate recognition |
| `tests/` | Unit tests (`python tests/test_plate_format.py`) |

## Prerequisites

- **Python 3** with `pip` (project often uses a conda env named `delhack`)
- **Node.js** and npm (for dashboard and realtime)
- **PostgreSQL** with pgvector (schema used by visitors/users; see `app/db/`)
- **Expo Go** on a phone (optional, for mobile)

## Configuration and secrets

Create a **`.env` file in the repository root** (it is gitignored). Never commit real credentials.

```bash
# Email alerts (RED incidents) — use an app password for Gmail, not your login password
SMTP_EMAIL=your-alert-address@gmail.com
SMTP_PASSWORD=your-app-specific-password

# Optional — which responder plugins run on a detection decision (see
# "Responder plugin architecture" below). Defaults to email,push,sound,realtime.
# ENABLED_RESPONDER_PLUGINS=email,push,sound,realtime

# Optional — wire in app/db if you move off defaults
# DATABASE_URL=postgresql+asyncpg://user:pass@localhost/uwsd
```

The backend loads this file via `python-dotenv` in `app/main.py`. `SMTP_PASSWORD` and related values must stay out of version control; the root `.gitignore` ignores `.env` and `.env.*` (with an optional committed `.env.example` template if you add one later).

## Quick start

For the full multi-process demo sequence, see **[RUN_GUIDE.md](./RUN_GUIDE.md)**. In short:

1. **Realtime** — `cd realtime && npm install && node server.js` (port **4000**)
2. **Dashboard** — `cd dashboard && npm install && npm run dev` (port **3000**)
3. **API** — install `requirements.txt`, then `uvicorn app.main:app --reload --host 0.0.0.0` (port **8000**; `0.0.0.0` lets the phone reach it)
4. **Mobile** — `cd mobile && npm install && npx expo start`  
   Phone and laptop on the same Wi-Fi; the app finds the laptop automatically from the Expo dev server address (`mobile/constants/api.ts`). Override with `EXPO_PUBLIC_BACKEND_IP` in `mobile/.env`.
5. **Camera** — `python camera_stream.py` (with the same Python env as the API)

## API overview

- REST under `/api` (visitors, recognition, stats, etc.)
- Alert device registration under `/api/alerts/`
- CORS is permissive in development; tighten for production

## Responder plugin architecture

Every recognition decision (`GREEN`/`YELLOW`/`RED`, from `app/services/decision_engine.py`) is fanned out to a set of **responder plugins** in `app/plugins/`, instead of each alert channel being hardcoded into the recognition endpoints:

- `app/plugins/base.py` — the `ResponderPlugin` interface (`on_detection(decision)`)
- `app/plugins/registry.py` — resolves and dispatches the enabled plugins
- `app/plugins/responders/` — the built-in plugins:
  - `email_plugin.py`, `push_plugin.py`, `sound_plugin.py`, `realtime_plugin.py` — wrap the existing email/push/sound/dashboard-relay behavior
  - `drone_plugin.py` — **reserved for the Ryzo drone integration**. Implements the same interface but `on_detection` is currently a no-op; the module docstring lays out what needs to happen (SDK dependency, tracking state, following logic off the detection bbox) when that lands.

Which plugins run is controlled by the `ENABLED_RESPONDER_PLUGINS` env var (see Configuration above) — a comma-separated list of plugin names. It defaults to `email,push,sound,realtime`; `drone` is registered but left out of the default until it's implemented.

To add a new responder (e.g. SMS, Slack, or the drone once it's ready): create a `ResponderPlugin` subclass in `app/plugins/responders/`, register it in `_AVAILABLE` in `app/plugins/registry.py`, and add its name to `ENABLED_RESPONDER_PLUGINS`.

## Time-aware visitor authorization

Recognition answers two questions: **who is this person, and are they authorized to be here right now?**

| Situation | Result |
|---|---|
| Known user (`public.users`) | 🟢 GREEN |
| Recognised visitor, pass valid now | 🟡 YELLOW — "Rahul, pass valid until 12:00 PM" |
| Recognised visitor, pass expired / not yet valid | 🔴 RED — "Rahul, pass expired at 12:00 PM" |
| Recognised visitor who checked out | 🔴 RED — "Rahul, checked out" |
| Nobody recognised | 🔴 RED — unknown |

- `app/services/visitor_pass.py` holds the single pass-state rule, shared by the face pipeline and the QR validator so they can never disagree. Times are compared in UTC (the columns store UTC wall time).
- `app/services/decision_engine.py` matches visitors **without** filtering by validity, so an expired visitor is still identified by name. If one person has several passes, a valid one wins.
- Every decision carries `reason` (e.g. `VISITOR_EXPIRED`) and a human `detail`, shown on the camera overlay, dashboard, mobile app, email and push.
- `app/utils/recognition_client.py` (used by both camera scripts) re-checks each tracked face every 3 s in the background. A same-person result can change the track's state, so a visitor turns from YELLOW to RED **without leaving the frame** within ~3 s of expiry or checkout.
- RED email/push alerts are rate-limited per person and reason (`RED_ALERT_COOLDOWN_SECONDS`, default 60). The alarm sound has a 5 s cooldown.
- `GET /api/metrics` returns decisions by status/reason and alerts sent vs. suppressed. `camera_stream.py` prints frames, face observations, recognition calls, the share avoided by the 3 s gate, and state changes.

**Demo (dummy data):** with the API and `camera_stream.py` running, issue a short pass to a face that is *not* an enrolled user:

```bash
python demo_visitor_pass.py create --name Rahul --webcam --minutes 2   # or --photo face.jpg
python demo_visitor_pass.py checkout <visitor_id>                      # optional: RED via checkout
python demo_visitor_pass.py metrics
```

## Vehicle number-plate recognition

Upload a **photo or video** on the dashboard's **Vehicles** page (or use `demo_plate.py`) and the API reads every Indian number plate in it, logs each read, and checks it against the known-vehicle list:

| Plate is… | Result |
|---|---|
| Registered (owner, type on file) | 🟢 GREEN — "Registered vehicle — Dr. Ragesh" |
| Not on file | 🟡 YELLOW — unknown vehicle |
| Blacklisted | 🔴 RED — email / push / alarm through the same responder plugins as faces |

- `app/services/plate_service.py` — EasyOCR (A–Z/0–9 only) finds text, then fragments that sit side by side or stacked are joined, so two-line bike plates read as one plate. Photos get a second, contrast-boosted pass if nothing is found.
- `app/services/plate_format.py` — Indian plate rules (`MH12 AB 1234`, Delhi `DL3C AB 1234`, Bharat series `22 BH 1234 AA`, state codes). OCR mix-ups are fixed by position (`0`→`O` in the state, `O`→`0` in the number, `8`→`B` in the series…), and text that can't be a plate — shop signs, stickers — is dropped. Pure Python; tested in `tests/test_plate_format.py`.
- **Video:** frames are sampled at 2/s (max 90), near-identical frames are skipped, and reads are pooled across frames: a plate must appear in 2+ frames (or once with high confidence), and one-character misreads are merged into the reading seen most often.
- `app/api/plates.py` — `POST /api/plates/recognize`, `GET /api/plates/reads`, `GET/POST /api/vehicles`, `POST/DELETE /api/vehicles/{plate}/blacklist`.
- Tables `vehicle.vehicles` and `vehicle.plate_reads` are created automatically on API startup (`app/db/vehicle_schema.py`). If the database is down, recognition still returns results, marked `"logged": false`.
- The first read loads the OCR model (and downloads ~100 MB the very first time), so it takes longer.

Settings (optional `.env`): `PLATE_SAMPLE_FPS` (2), `PLATE_MAX_FRAMES` (90), `PLATE_MIN_FRAMES` (2), `PLATE_MAX_UPLOAD_MB` (200), `PLATE_OCR_GPU` (0). The dashboard reads the API address from `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`).

```bash
python demo_plate.py register "MH 12 AB 1234" --owner "Dr. Ragesh" --type Car
python demo_plate.py blacklist "KA 02 MN 1826"
python demo_plate.py read path/to/gate.mp4      # prints plates, saves an annotated frame
python demo_plate.py list
```

## Security notes

- Treat **`.env`** like production secrets: restrict file permissions and rotate **SMTP** credentials if they were ever committed or leaked.
- Prefer **app passwords** (or OAuth) for SMTP, not your primary account password.
- The mobile app's API address comes from `mobile/constants/api.ts` (`EXPO_PUBLIC_BACKEND_IP` for builds outside Expo Go).

## License

All rights reserved — see [LICENSE](./LICENSE). This is not an open-source project; no reuse, modification, or redistribution is permitted without the copyright holder's written permission.
