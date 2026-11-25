import numpy as np
from insightface.app import FaceAnalysis

# Only load the two models we actually use. buffalo_l also ships 2D/3D
# landmark and gender/age models that FaceAnalysis runs on every face by
# default; their output is never read, so skipping them makes each call
# noticeably faster and uses less memory. The embedding is unchanged
# (recognition only needs the detector's 5 keypoints).
app = FaceAnalysis(
    name="buffalo_l",
    allowed_modules=["detection", "recognition"],
    providers=["CPUExecutionProvider"]
)

app.prepare(ctx_id=0, det_size=(640, 640))


def get_face_embedding(image: np.ndarray):
    faces = app.get(image)

    if not faces:
        return None

    face = max(faces, key=lambda f: (f.bbox[2]-f.bbox[0]) * (f.bbox[3]-f.bbox[1]))

    return {
        "embedding": face.embedding.tolist(),
        "bbox": face.bbox.astype(int).tolist()
    }