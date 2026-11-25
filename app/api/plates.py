"""
Vehicle plate recognition API.

    POST   /api/plates/recognize          upload a photo or video -> plates found
    GET    /api/plates/reads              recent plate reads
    GET    /api/vehicles                  known + seen vehicles, with last seen
    POST   /api/vehicles                  register a known vehicle (owner, type)
    POST   /api/vehicles/{plate}/blacklist
    DELETE /api/vehicles/{plate}/blacklist

Every plate read is logged to vehicle.plate_reads and checked against
vehicle.vehicles, then sent through the same responder plugins as face
recognition: REGISTERED -> GREEN, unknown -> YELLOW, BLACKLISTED -> RED
(so a blacklisted car triggers the email / push / sound alerts).
"""

import os
import shutil
import tempfile
from typing import Dict, List, Literal, Optional

import cv2
import numpy as np
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.plugins.registry import dispatch
from app.services import metrics, plate_service
from app.services.plate_format import parse_plate

router = APIRouter()

MAX_UPLOAD_MB = int(os.getenv("PLATE_MAX_UPLOAD_MB", "200"))
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}

_DECISION = {
    "REGISTERED": ("GREEN", "VEHICLE_REGISTERED", "Registered vehicle"),
    "UNKNOWN": ("YELLOW", "VEHICLE_UNKNOWN", "Unregistered vehicle"),
    "BLACKLISTED": ("RED", "VEHICLE_BLACKLISTED", "Blacklisted vehicle"),
}


def _media_kind(file: UploadFile) -> Optional[str]:
    ctype = (file.content_type or "").lower()
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ctype.startswith("image/") or ext in IMAGE_EXT:
        return "image"
    if ctype.startswith("video/") or ext in VIDEO_EXT:
        return "video"
    return None


def _canonical(plate: str):
    match = parse_plate(plate)
    if not match:
        raise HTTPException(422, f"'{plate}' is not a valid Indian number plate")
    return match


def _iso(value):
    return value.isoformat() if value is not None else None


def _save_upload(file: UploadFile, suffix: str) -> str:
    limit = MAX_UPLOAD_MB * 1024 * 1024
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        written = 0
        while chunk := file.file.read(1024 * 1024):
            written += len(chunk)
            if written > limit:
                tmp.close()
                os.unlink(tmp.name)
                raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB")
            tmp.write(chunk)
        return tmp.name


async def _registrations(db: AsyncSession, plates: List[str]) -> Dict[str, Dict]:
    if not plates:
        return {}
    stmt = text(
        "SELECT plate, owner, vehicle_type, status FROM vehicle.vehicles WHERE plate IN :plates"
    ).bindparams(bindparam("plates", expanding=True))
    rows = (await db.execute(stmt, {"plates": plates})).mappings().all()
    return {r["plate"]: dict(r) for r in rows}


@router.post("/plates/recognize")
async def recognize_plates(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    kind = _media_kind(file)
    if kind is None:
        raise HTTPException(415, "Upload a photo (jpg/png) or a video (mp4/mov)")

    if kind == "image":
        contents = await file.read()
        if len(contents) > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB")
        image = cv2.imdecode(np.frombuffer(contents, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise HTTPException(400, "Could not read the image")
        result = await run_in_threadpool(plate_service.recognize_image, image)
    else:
        suffix = os.path.splitext(file.filename or "")[1] or ".mp4"
        path = await run_in_threadpool(_save_upload, file, suffix)
        try:
            result = await run_in_threadpool(plate_service.recognize_video, path)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        finally:
            os.unlink(path)

    plates = result["plates"]
    logged, db_error = True, None
    try:
        known = await _registrations(db, [p["plate"] for p in plates])
        for p in plates:
            row = known.get(p["plate"])
            p["registration"] = row["status"] if row else "UNKNOWN"
            p["owner"] = row["owner"] if row else None
            p["vehicle_type"] = row["vehicle_type"] if row else None
            await db.execute(
                text("""
                INSERT INTO vehicle.plate_reads
                    (plate, display, raw_text, confidence, source, filename, frames_seen, video_time_s)
                VALUES (:plate, :display, :raw, :conf, :source, :filename, :frames, :t)
                """),
                {"plate": p["plate"], "display": p["display"], "raw": p["raw_text"],
                 "conf": p["confidence"], "source": result["source"], "filename": file.filename,
                 "frames": p["frames_seen"], "t": p["video_time_s"]},
            )
        await db.commit()
    except Exception as exc:  # results are still useful without the DB
        await db.rollback()
        logged, db_error = False, str(exc).splitlines()[0]
        print("[plates] DB error:", db_error)
        for p in plates:
            p.setdefault("registration", "UNKNOWN")
            p.setdefault("owner", None)
            p.setdefault("vehicle_type", None)

    for p in plates:
        status, reason, detail = _DECISION[p["registration"]]
        metrics.incr("plate_reads_total")
        metrics.incr(f"plate_reads_registration.{p['registration']}")
        if p["owner"]:
            detail = f"{detail} — {p['owner']}"
        background_tasks.add_task(dispatch, {
            "status": status, "identity": p["display"], "confidence": p["confidence"],
            "category": "vehicle", "reason": reason, "detail": detail, "plate": p["plate"],
        })

    frame = result.pop("_frame", None)
    preview = result.pop("_preview_plates", [])
    result["annotated_image"] = plate_service.annotate(frame, preview) if frame is not None else None
    result["logged"] = logged
    if db_error:
        result["db_error"] = db_error
    return result


@router.get("/plates/reads")
async def plate_reads(limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(text("""
        SELECT r.id, r.plate, r.display, r.confidence, r.source, r.filename, r.frames_seen,
               r.video_time_s, r.read_at, COALESCE(v.status, 'UNKNOWN') AS registration, v.owner
        FROM vehicle.plate_reads r
        LEFT JOIN vehicle.vehicles v ON v.plate = r.plate
        ORDER BY r.read_at DESC
        LIMIT :limit
    """), {"limit": limit})).mappings().all()
    return [{**r, "read_at": _iso(r["read_at"]),
             "confidence": round(r["confidence"], 3) if r["confidence"] is not None else None,
             "video_time_s": round(r["video_time_s"], 2) if r["video_time_s"] is not None else None}
            for r in rows]


@router.get("/vehicles")
async def list_vehicles(limit: int = Query(200, ge=1, le=1000), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(text("""
        WITH seen AS (
            SELECT plate, MAX(display) AS display, MAX(read_at) AS last_seen,
                   COUNT(*) AS times_seen,
                   COUNT(*) FILTER (WHERE read_at >= NOW() - INTERVAL '24 hours') AS seen_24h
            FROM vehicle.plate_reads
            GROUP BY plate
        )
        SELECT COALESCE(v.plate, s.plate) AS plate,
               COALESCE(v.display, s.display) AS display,
               v.owner, v.vehicle_type,
               COALESCE(v.status, 'UNKNOWN') AS registration,
               s.last_seen,
               COALESCE(s.times_seen, 0) AS times_seen,
               COALESCE(s.seen_24h, 0) AS seen_24h
        FROM vehicle.vehicles v
        FULL OUTER JOIN seen s ON s.plate = v.plate
        ORDER BY s.last_seen DESC NULLS LAST, plate
        LIMIT :limit
    """), {"limit": limit})).mappings().all()
    return [{**r, "last_seen": _iso(r["last_seen"])} for r in rows]


class VehicleIn(BaseModel):
    plate: str = Field(..., min_length=4, max_length=20)
    owner: Optional[str] = Field(None, max_length=120)
    vehicle_type: Optional[str] = Field(None, max_length=40)
    status: Literal["REGISTERED", "BLACKLISTED"] = "REGISTERED"


@router.post("/vehicles")
async def register_vehicle(body: VehicleIn, db: AsyncSession = Depends(get_db)):
    match = _canonical(body.plate)
    await db.execute(text("""
        INSERT INTO vehicle.vehicles (plate, display, owner, vehicle_type, status)
        VALUES (:plate, :display, :owner, :vtype, :status)
        ON CONFLICT (plate) DO UPDATE
        SET display = EXCLUDED.display, owner = EXCLUDED.owner,
            vehicle_type = EXCLUDED.vehicle_type, status = EXCLUDED.status, updated_at = NOW()
    """), {"plate": match.plate, "display": match.display, "owner": body.owner or None,
           "vtype": body.vehicle_type or None, "status": body.status})
    await db.commit()
    return {"plate": match.plate, "display": match.display, "registration": body.status}


@router.post("/vehicles/{plate}/blacklist")
async def blacklist_vehicle(plate: str, db: AsyncSession = Depends(get_db)):
    match = _canonical(plate)
    await db.execute(text("""
        INSERT INTO vehicle.vehicles (plate, display, status)
        VALUES (:plate, :display, 'BLACKLISTED')
        ON CONFLICT (plate) DO UPDATE SET status = 'BLACKLISTED', updated_at = NOW()
    """), {"plate": match.plate, "display": match.display})
    await db.commit()
    return {"plate": match.plate, "registration": "BLACKLISTED"}


@router.delete("/vehicles/{plate}/blacklist")
async def unblacklist_vehicle(plate: str, db: AsyncSession = Depends(get_db)):
    """Registered owners go back to REGISTERED; plates with no owner go back to unknown."""
    match = _canonical(plate)
    row = (await db.execute(
        text("SELECT owner FROM vehicle.vehicles WHERE plate = :plate"), {"plate": match.plate}
    )).first()
    if row is None:
        raise HTTPException(404, "Vehicle is not blacklisted")
    if row[0]:
        await db.execute(text("""
            UPDATE vehicle.vehicles SET status = 'REGISTERED', updated_at = NOW() WHERE plate = :plate
        """), {"plate": match.plate})
        registration = "REGISTERED"
    else:
        await db.execute(text("DELETE FROM vehicle.vehicles WHERE plate = :plate"), {"plate": match.plate})
        registration = "UNKNOWN"
    await db.commit()
    return {"plate": match.plate, "registration": registration}
