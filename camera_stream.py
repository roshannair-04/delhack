import cv2
import time
from insightface.app import FaceAnalysis
from app.utils.tracker import CentroidTracker
from app.utils.recognition_client import RecognitionClient, draw_track

API_URL = "http://127.0.0.1:8000/api/recognize_embedding"
INTERVAL = 3          # seconds between recognition calls per tracked face
STATS_EVERY = 10      # print pipeline counters every N seconds

# Only detection + recognition: the landmark and gender/age models that
# FaceAnalysis loads by default run on every face but are never used here.
face_app = FaceAnalysis(
    allowed_modules=["detection", "recognition"],
    providers=["CPUExecutionProvider"],
)
face_app.prepare(ctx_id=0, det_size=(320, 320))

tracker = CentroidTracker()
client = RecognitionClient(API_URL, interval=INTERVAL)

cap = cv2.VideoCapture(0)
cap.set(3, 640)
cap.set(4, 480)

print("🎥 Multi-face tracking running...")
last_stats = time.time()

while True:
    start = time.time()
    ret, frame = cap.read()
    if not ret:
        break

    faces = face_app.get(frame)
    objects = tracker.update([face.bbox.astype(int) for face in faces])
    client.new_frame(objects.keys())

    for object_id, centroid in list(objects.items()):
        # Skip tracks that weren't matched to a face this frame: otherwise a
        # "ghost" track gets drawn on (and re-recognised against) someone
        # else's face for up to max_disappeared frames.
        if tracker.disappeared.get(object_id, 0) > 0:
            continue

        # Match the tracker object to the nearest detected face in this frame
        best_face = min(
            faces,
            key=lambda f: ((f.bbox[0] + f.bbox[2]) / 2 - centroid[0]) ** 2
                        + ((f.bbox[1] + f.bbox[3]) / 2 - centroid[1]) ** 2,
            default=None,
        )
        if best_face is None:
            continue

        # Recognition is gated per track (every INTERVAL s) and runs in the
        # background; the box below always shows the latest known state.
        # The RED alert sound is played by the API's "sound" responder.
        client.observe(object_id, best_face.embedding)
        draw_track(cv2, frame, best_face.bbox.astype(int), client, object_id)

    fps = 1 / max(time.time() - start, 1e-6)
    cv2.putText(frame, f"FPS: {int(fps)}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    s = client.stats
    cv2.putText(frame, f"Recognition calls: {s['api_calls']} / {s['observations']} face observations",
                (10, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)

    if time.time() - last_stats > STATS_EVERY:
        print(f"[stats] {client.summary()}")
        last_stats = time.time()

    cv2.imshow("UWSD Multi-Face Tracking", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

print(f"[stats] final: {client.summary()}")
client.shutdown()
cap.release()
cv2.destroyAllWindows()
