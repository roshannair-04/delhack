from fastapi import APIRouter, UploadFile, File, Depends, BackgroundTasks
from fastapi.concurrency import run_in_threadpool
import numpy as np
import cv2
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.face_service import get_face_embedding
from app.services.decision_engine import classify_face
from app.db.session import get_db
from app.plugins.registry import dispatch
from app.services import metrics

from pydantic import BaseModel

router = APIRouter()

class EmbedReq(BaseModel):
    embedding: list


def _record(decision):
    metrics.incr("decisions_total")
    metrics.incr(f"decisions_status.{decision['status']}")
    metrics.incr(f"decisions_reason.{decision.get('reason', 'NONE')}")


@router.get("/metrics")
async def get_metrics():
    """Counters for decisions and responder alerts (sent vs. suppressed)."""
    return metrics.snapshot()

@router.post("/recognize_embedding")
async def recognize_embedding_endpoint(
    req: EmbedReq,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    embedding_arr = np.array(req.embedding)
    decision = await classify_face(embedding_arr, db)

    # default bbox placeholder
    decision["bbox"] = [0, 0, 100, 100]
    _record(decision)

    # Responders (SMTP email, Expo push, realtime relay, sound) are slow,
    # blocking I/O. Run them after the response is sent, in the threadpool,
    # so the camera gets its answer immediately and the event loop stays free.
    background_tasks.add_task(dispatch, dict(decision))

    return decision


@router.post("/recognize")
async def recognize_face(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db)
):
    contents = await file.read()

    np_img = np.frombuffer(contents, np.uint8)
    image = cv2.imdecode(np_img, cv2.IMREAD_COLOR)

    if image is None:
        return {"status": "invalid_image"}

    # InsightFace inference is CPU-bound; keep it off the event loop.
    result = await run_in_threadpool(get_face_embedding, image)

    if not result:
        return {"status": "no_face_detected"}

    embedding = result["embedding"]
    bbox = result["bbox"]

    decision = await classify_face(embedding, db)

    # attach bbox
    decision["bbox"] = bbox
    _record(decision)

    background_tasks.add_task(dispatch, dict(decision))

    return decision
