import cv2
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
from insightface.app import FaceAnalysis
from app.utils.tracker import CentroidTracker
from app.utils.recognition_client import RecognitionClient, draw_track

# Initialize AI (detection + recognition only; see camera_stream.py)
face_app = FaceAnalysis(
    allowed_modules=["detection", "recognition"],
    providers=["CPUExecutionProvider"],
)
face_app.prepare(ctx_id=0, det_size=(320, 320))

API_URL = "http://127.0.0.1:8000/api/recognize_embedding"

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def generate_frames():
    cap = cv2.VideoCapture(0)
    cap.set(3, 640)
    cap.set(4, 480)

    tracker = CentroidTracker()
    client = RecognitionClient(API_URL, interval=3)

    try:
        while True:
            success, frame = cap.read()
            if not success:
                break

            faces = face_app.get(frame)
            objects = tracker.update([face.bbox.astype(int) for face in faces])
            client.new_frame(objects.keys())

            for object_id, centroid in list(objects.items()):
                # Skip tracks not matched to a face this frame (ghost boxes).
                if tracker.disappeared.get(object_id, 0) > 0:
                    continue

                best_face = min(
                    faces,
                    key=lambda f: ((f.bbox[0] + f.bbox[2]) / 2 - centroid[0]) ** 2
                                + ((f.bbox[1] + f.bbox[3]) / 2 - centroid[1]) ** 2,
                    default=None,
                )
                if best_face is None:
                    continue

                client.observe(object_id, best_face.embedding)
                draw_track(cv2, frame, best_face.bbox.astype(int), client, object_id)

            _, buffer = cv2.imencode('.jpg', frame)
            frame_bytes = buffer.tobytes()
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
    finally:
        print(f"[stats] {client.summary()}")
        client.shutdown()
        cap.release()

@app.get("/video_feed")
def video_feed():
    return StreamingResponse(generate_frames(), media_type="multipart/x-mixed-replace; boundary=frame")

if __name__ == "__main__":
    print("Starting MJPEG Stream on port 8001...")
    uvicorn.run(app, host="127.0.0.1", port=8001)
