from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import uuid4
from datetime import timedelta
import qrcode
import base64
from io import BytesIO
import numpy as np
import cv2
from sqlalchemy import text

from app.db.session import get_db
from app.services.face_service import get_face_embedding
from app.services.visitor_pass import (
    VALID, describe, iso_utc, pass_state, utc_now,
)

router = APIRouter()

QR_PREFIX = "VISITOR:"


def _normalize_qr(qr_code: str) -> str:
    """The DB stores "VISITOR:<uuid>", but the mobile scanner strips the
    prefix and sends the bare UUID. Accept both forms."""
    return qr_code if qr_code.startswith(QR_PREFIX) else f"{QR_PREFIX}{qr_code}"


@router.post("/visitor/create")
async def create_visitor(
    name: str,
    phone: str,
    # Pass length. Default 2 hours as before; short values (e.g. 2) make
    # the YELLOW -> RED expiry demoable live.
    valid_minutes: int = Query(120, ge=1, le=24 * 60),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db)
):
    visitor_id = str(uuid4())
    valid_from = utc_now()
    valid_to = valid_from + timedelta(minutes=valid_minutes)

    contents = await file.read()
    np_img = np.frombuffer(contents, np.uint8)
    image = cv2.imdecode(np_img, cv2.IMREAD_COLOR)

    if image is None:
        return {"error": "Invalid image"}

    result = await run_in_threadpool(get_face_embedding, image)

    if not result:
        return {"error": "No face detected"}

    embedding = result["embedding"]
    embedding_list = embedding.tolist() if hasattr(embedding, "tolist") else embedding

    qr_payload = f"{QR_PREFIX}{visitor_id}"

    qr = qrcode.make(qr_payload)
    buffer = BytesIO()
    qr.save(buffer, format="PNG")
    qr_base64 = base64.b64encode(buffer.getvalue()).decode()

    try:
        await db.execute(
            text("""
            INSERT INTO visitor.visitors
            (id, name, phone, embedding, qr_code, valid_from, valid_to)
            VALUES (:id, :name, :phone, CAST(:embedding AS vector), :qr, :vf, :vt)
            """),
            {
                "id": visitor_id,
                "name": name,
                "phone": phone,
                "embedding": str(embedding_list),
                "qr": qr_payload,
                "vf": valid_from,
                "vt": valid_to,
            },
        )
        await db.commit()
    except Exception as e:
        await db.rollback()
        print("DB Error visitor:", e)
        return {"error": f"Database error: {str(e)}"}

    return {
        "visitor_id": visitor_id,
        "qr_code": qr_base64,
        "valid_till": iso_utc(valid_to),
        "detail": describe(VALID, valid_from, valid_to),
    }

@router.post("/visitor/checkout/{qr_code}")
async def checkout(qr_code: str, db: AsyncSession = Depends(get_db)):
    row = (await db.execute(text("""
        UPDATE visitor.visitors
        SET checked_out = TRUE
        WHERE qr_code = :qr
        RETURNING name
    """), {"qr": _normalize_qr(qr_code)})).first()

    if row is None:
        await db.rollback()
        raise HTTPException(404, "No visitor pass with this QR code")

    await db.commit()

    return {"message": "Visitor checked out", "name": row.name}

@router.get("/visitor/validate/{qr_code}")
async def validate(qr_code: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(text("""
        SELECT name, valid_from, valid_to, checked_out
        FROM visitor.visitors
        WHERE qr_code = :qr
    """), {"qr": _normalize_qr(qr_code)})

    row = result.first()

    if not row:
        return {"status": "INVALID"}

    # Same rule the face pipeline uses (app/services/visitor_pass.py), so
    # the QR scanner and the camera can never disagree about a pass.
    state = pass_state(row.valid_from, row.valid_to, row.checked_out)
    detail = describe(state, row.valid_from, row.valid_to)

    if state != VALID:
        return {"status": "EXPIRED", "reason": state, "detail": detail, "name": row.name}

    return {
        "status": "VALID",
        "name": row.name,
        "reason": state,
        "detail": detail,
        "valid_until": iso_utc(row.valid_to),
    }

@router.get("/stats")
async def stats(db: AsyncSession = Depends(get_db)):
    # One table scan instead of three separate COUNT queries.
    row = (await db.execute(text("""
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE checked_out = FALSE
                               AND valid_from <= :now AND valid_to > :now) AS active,
            COUNT(*) FILTER (WHERE created_at::date = CURRENT_DATE) AS today
        FROM visitor.visitors
    """), {"now": utc_now()})).first()
    total = row.total or 0
    active_on_campus = row.active or 0
    entries_today = row.today or 0

    return {
        "visitors": total,
        "total_visitors": total,
        "active_on_campus": active_on_campus,
        "entries_today": entries_today,
    }
