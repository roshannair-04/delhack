# UWSD Launch Guide 🚀

To fire up the entire AI platform, you'll need to open **5 separate terminal tabs/windows** and run one piece of the system in each, plus a 6th for the visitor-pass demo.

### One-time setup
```bash
conda activate delhack
pip install -r requirements.txt      # now includes python-multipart, requests, scipy, easyocr
cd realtime && npm install && cd ..
cd dashboard && npm install && cd ..
cd mobile && npm install && cd ..
```
Optional `.env` settings (all have sensible defaults):
```bash
RED_ALERT_COOLDOWN_SECONDS=60   # min gap between repeat RED emails/pushes for the same person + reason
FACE_MATCH_THRESHOLD=0.3        # face match cut-off (raise after testing on your own faces)
DATABASE_URL=postgresql+asyncpg://localhost/uwsd
```

Here is your exact launch sequence:

### Terminal 1: Real-Time Socket Server (The Core Router)
This server brokers the events from your AI directly to the frontend dashboards.
```bash
cd realtime
node server.js
```
*(You should see: `🔥 Realtime server running on http://localhost:4000`)*

### Terminal 2: The Next.js Web Dashboard
This hosts your clean React monitoring UI.
```bash
cd dashboard
npm run dev
```
*(Once it compiles, open **http://localhost:3000** in your web browser)*

### Terminal 3: The FastAPI Backend
This runs your core endpoints, database hookups, visitor passes, alerts, and the alert sound. Make sure your `delhack` conda environment is active!
```bash
conda activate delhack
uvicorn app.main:app --reload --host 0.0.0.0   # 0.0.0.0 so the phone app can reach it
```
*(You should see: `INFO: Uvicorn running on http://127.0.0.1:8000` and `[plugins] Enabled responder plugins: email, push, sound, realtime`)*

### Terminal 4: The Mobile Expo App (Optional, but highly recommended)
Put the phone and the Mac on the **same Wi-Fi**. No IP to edit: the app finds the Mac from the Expo dev server's address (`mobile/constants/api.ts`). For tunnel mode or another machine, set `EXPO_PUBLIC_BACKEND_IP=<ip>` in `mobile/.env`. The API must be started with `--host 0.0.0.0` (Terminal 3) or the phone can't reach it.
```bash
cd mobile
npx expo start
```
*(This will generate a QR code in your terminal. You can scan it using the "Expo Go" app on your iOS or Android phone to view live alerts dynamically!)*

### Terminal 5: The AI Vision Camera Loop
Once all the servers above are happily humming along, you'll launch the actual eye of the system:
```bash
conda activate delhack
python camera_stream.py
```
*(A `UWSD Multi-Face Tracking` window opens. New faces show a grey **Identifying…** box for a moment, then turn GREEN / YELLOW / RED. Every 10 s the terminal prints `[stats]` — frames, face observations, recognition calls, and how many calls the 3-second gate avoided.)*

> **Dashboard "Live Feed" page instead?** That page needs `python stream_server.py` (port 8001) **instead of** `camera_stream.py` — both use the webcam, so run only one of them.

### Terminal 6: Visitor-Pass Demo (dummy data)
Issues a short visitor pass so you can show a pass expiring live. Use someone who is **not** an enrolled user (enrolled users are always GREEN).
```bash
conda activate delhack
python demo_visitor_pass.py create --name Rahul --minutes 2 --photo path/to/face.jpg --open
#   or: --webcam  (takes the photo with a 3-second countdown)
```
`--open` shows the pass QR (saved as `visitor_pass_rahul.png`): scan it with the guard app's QR scanner → **ACTIVE PASS** → *Check out visitor*. Scan again → **DENY ENTRY: Visitor already checked out**.
It prints a `visitor_id` and the exact expiry time. Other commands:
```bash
python demo_visitor_pass.py status   <visitor_id>   # current pass state
python demo_visitor_pass.py checkout <visitor_id>   # check out -> RED
python demo_visitor_pass.py metrics                 # decisions + alerts sent/suppressed
```

### Terminal 7: Number-Plate Demo (photo or video)
Needs only the API (Terminal 3). The first read loads the OCR model, so do one warm-up read before you present.
```bash
conda activate delhack
python demo_plate.py register "MH 12 AB 1234" --owner "Dr. Ragesh" --type Car
python demo_plate.py blacklist "KA 02 MN 1826"
python demo_plate.py read path/to/car.jpg       # or a .mp4 / .mov video
```
Or open **http://localhost:3000/vehicles** and drop a photo or video on the **Plate Recognition** box.

---

## 🎬 The Pitch Demo Flow

1. Have the Dashboard (**Terminal 2**, Web Browser) open on half your monitor.
2. Have the Camera Stream (`UWSD Multi-Face Tracking` window) open on the other half.
3. Bring your registered face into the camera → `GREEN` box → watch the dashboard instantly update!
4. Show an unregistered face / picture → `RED` box + Sosumi alert sound → the dashboard flags an intrusion and Gmail sends an alert to your inbox.
5. **Time-aware visitor pass:** issue Rahul a 2-minute pass (Terminal 6), then bring Rahul's face in front of the camera:
   - while the pass is valid → 🟡 **YELLOW** — `Rahul (pass valid)`
   - once it expires → 🔴 **RED** — `Rahul (pass expired)`, within ~3 seconds, **without him leaving the frame**
   - or run `checkout` while he's on camera → 🔴 **RED** — `Rahul (checked out)`

   The dashboard, phone and email all show the reason (e.g. *"Visitor pass expired at 12:00 PM"*).
6. **Number plates:** on the Vehicles page, drop in a gate video → each plate shows as Registered / Unknown / Blacklisted with the annotated frame. A blacklisted plate fires the same RED email / push / alarm as an intruder.
7. Close with the numbers: `python demo_visitor_pass.py metrics` and the `[stats]` line in Terminal 5 (e.g. *"92% of recognition calls avoided by the 3 s gate"*).

### Good to know during the demo
- An unknown face standing in frame sends **one** email/push, then waits `RED_ALERT_COOLDOWN_SECONDS` (default 60 s) before repeating for the same person and reason. The alarm sound repeats at most every 5 s.
- Pass times are shown in your Mac's local time; they're stored in UTC.
- Re-running `create` for the same person adds a new pass. The newest valid pass wins, so old expired passes don't cause false REDs.
