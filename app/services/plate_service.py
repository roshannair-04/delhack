"""
Vehicle number-plate recognition for photos and videos.

    frame -> EasyOCR (text boxes, A-Z0-9 only) -> join fragments that sit
    side by side or stacked (two-line plates) -> plate_format.parse_plate()
    -> plates with confidence and bbox

For video, frames are sampled (PLATE_SAMPLE_FPS, default 2/s, at most
PLATE_MAX_FRAMES), near-identical frames are skipped, and each plate's
reads are pooled across frames so one bad frame can't produce a wrong
plate: a plate counts once it's seen in PLATE_MIN_FRAMES frames (or
once with high confidence), and one-character misreads are merged into
the reading seen most often.

The EasyOCR model loads on first use (and downloads ~100 MB the very
first time), so the first request is slow; later ones are not.
"""

import base64
import os
import threading
import time
from typing import Dict, List, Optional

import cv2
import numpy as np

from app.services.plate_format import parse_plate

ALLOWLIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
MAX_SIDE = int(os.getenv("PLATE_MAX_SIDE", "1280"))
ENHANCE_MAX_SIDE = 1600         # retry-pass size cap for photos with no plate found
SAMPLE_FPS = float(os.getenv("PLATE_SAMPLE_FPS", "2"))
MAX_FRAMES = int(os.getenv("PLATE_MAX_FRAMES", "90"))
MIN_FRAMES = int(os.getenv("PLATE_MIN_FRAMES", "2"))
SINGLE_FRAME_CONFIDENCE = 0.6   # a video plate seen once still counts above this
MAX_TEXT_BOXES = 20             # per frame, highest-confidence first

_reader = None
_reader_lock = threading.Lock()
_ocr_lock = threading.Lock()    # EasyOCR isn't guaranteed thread-safe


def _get_reader():
    global _reader
    with _reader_lock:
        if _reader is None:
            import easyocr  # heavy import: keep it off API startup
            _reader = easyocr.Reader(
                ["en"], gpu=os.getenv("PLATE_OCR_GPU", "0") == "1", verbose=False
            )
    return _reader


# --------------------------------------------------------------- single frame

def _resize(frame: np.ndarray):
    h, w = frame.shape[:2]
    scale = min(1.0, MAX_SIDE / max(h, w))
    if scale < 1.0:
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return frame, scale


def _ocr(gray: np.ndarray) -> List[Dict]:
    with _ocr_lock:
        results = _get_reader().readtext(
            gray, allowlist=ALLOWLIST, paragraph=False,
            min_size=10, text_threshold=0.6, low_text=0.3,
        )
    boxes = []
    for points, text, conf in results:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        if text.strip():
            boxes.append({
                "x0": float(min(xs)), "y0": float(min(ys)),
                "x1": float(max(xs)), "y1": float(max(ys)),
                "text": text.strip(), "conf": float(conf),
            })
    boxes.sort(key=lambda b: b["conf"], reverse=True)
    return boxes[:MAX_TEXT_BOXES]


def _same_line(a: Dict, b: Dict) -> bool:
    """b continues a on the same line (e.g. "MH12" + "AB1234")."""
    ha, hb = a["y1"] - a["y0"], b["y1"] - b["y0"]
    overlap = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
    gap = b["x0"] - a["x1"]
    return (overlap > 0.5 * min(ha, hb) and -0.3 * ha < gap < 1.5 * max(ha, hb)
            and 0.5 < ha / max(hb, 1) < 2)


def _stacked(a: Dict, b: Dict) -> bool:
    """b is the second line under a (two-line bike / truck plates)."""
    wa, wb = a["x1"] - a["x0"], b["x1"] - b["x0"]
    ha, hb = a["y1"] - a["y0"], b["y1"] - b["y0"]
    overlap = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
    gap = b["y0"] - a["y1"]
    return (overlap > 0.3 * min(wa, wb) and -0.3 * ha < gap < 1.0 * max(ha, hb)
            and 0.5 < ha / max(hb, 1) < 2)


def _merge(parts: List[Dict]) -> Dict:
    length = sum(len(p["text"]) for p in parts)
    return {
        "x0": min(p["x0"] for p in parts), "y0": min(p["y0"] for p in parts),
        "x1": max(p["x1"] for p in parts), "y1": max(p["y1"] for p in parts),
        "text": "".join(p["text"] for p in parts),
        # weight by characters, so a long confident fragment dominates
        "conf": sum(p["conf"] * len(p["text"]) for p in parts) / max(length, 1),
    }


def _candidates(boxes: List[Dict]) -> List[Dict]:
    cands = [dict(b) for b in boxes]
    for a in boxes:
        for b in boxes:
            if a is b:
                continue
            if _same_line(a, b) or _stacked(a, b):
                cands.append(_merge([a, b]))
                for c in boxes:
                    if c is not a and c is not b and _same_line(b, c):
                        cands.append(_merge([a, b, c]))
    return cands


def _iou(a: Dict, b: Dict) -> float:
    ix = max(0.0, min(a["x1"], b["x1"]) - max(a["x0"], b["x0"]))
    iy = max(0.0, min(a["y1"], b["y1"]) - max(a["y0"], b["y0"]))
    inter = ix * iy
    union = ((a["x1"] - a["x0"]) * (a["y1"] - a["y0"])
             + (b["x1"] - b["x0"]) * (b["y1"] - b["y0"]) - inter)
    return inter / union if union > 0 else 0.0


def _plates_from_boxes(boxes: List[Dict], scale: float) -> List[Dict]:
    found = []
    for cand in _candidates(boxes):
        match = parse_plate(cand["text"])
        if not match:
            continue
        found.append({
            "plate": match.plate, "display": match.display, "kind": match.kind,
            "raw_text": cand["text"], "corrections": match.corrections,
            "confidence": round(cand["conf"], 3),
            "score": cand["conf"] - 0.1 * match.corrections,
            "box": cand,
        })
    # Best reading per plate region: overlapping candidates are the same plate.
    found.sort(key=lambda p: p["score"], reverse=True)
    kept: List[Dict] = []
    for p in found:
        if any(p["plate"] == k["plate"] or _iou(p["box"], k["box"]) > 0.3 for k in kept):
            continue
        kept.append(p)
    for p in kept:
        b = p.pop("box")
        p["bbox"] = [int(b["x0"] / scale), int(b["y0"] / scale),
                     int(b["x1"] / scale), int(b["y1"] / scale)]
    return kept


def read_frame(frame: np.ndarray, enhance: bool = False) -> List[Dict]:
    """Plates in one BGR frame. `enhance` retries harder on a miss (photos)."""
    small, scale = _resize(frame)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    plates = _plates_from_boxes(_ocr(gray), scale)
    if plates or not enhance:
        return plates
    # Small or low-contrast plate: boost local contrast and, for small
    # photos, upscale (capped so a miss on a big photo stays fast).
    boosted = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    up = min(2.0, ENHANCE_MAX_SIDE / max(gray.shape[:2]))
    if up > 1.05:
        boosted = cv2.resize(boosted, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    else:
        up = 1.0
    return _plates_from_boxes(_ocr(boosted), scale * up)


# --------------------------------------------------------------- annotation

def annotate(frame: np.ndarray, plates: List[Dict]) -> str:
    """Draw plate boxes; return a JPEG data URL (max 960 px wide)."""
    img = frame.copy()
    thick = max(2, img.shape[1] // 400)
    for p in plates:
        x0, y0, x1, y1 = p["bbox"]
        color = {"BLACKLISTED": (60, 60, 230), "REGISTERED": (80, 200, 80)}.get(
            p.get("registration"), (0, 190, 255))
        cv2.rectangle(img, (x0, y0), (x1, y1), color, thick)
        label = p["display"]
        size = max(0.6, img.shape[1] / 1400)
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, size, thick)
        ty = max(th + 8, y0 - 6)
        cv2.rectangle(img, (x0, ty - th - 8), (x0 + tw + 8, ty + 4), color, -1)
        cv2.putText(img, label, (x0 + 4, ty - 2), cv2.FONT_HERSHEY_SIMPLEX,
                    size, (255, 255, 255), thick, cv2.LINE_AA)
    if img.shape[1] > 960:
        img = cv2.resize(img, (960, int(img.shape[0] * 960 / img.shape[1])))
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode() if ok else ""


# --------------------------------------------------------------- photo / video

def recognize_image(image: np.ndarray) -> Dict:
    start = time.time()
    plates = read_frame(image, enhance=True)
    for p in plates:
        p["frames_seen"] = 1
        p["video_time_s"] = None
        p.pop("score", None)
    return {
        "source": "image", "frames_analyzed": 1, "duration_s": None,
        "processing_ms": int((time.time() - start) * 1000),
        "plates": plates, "_frame": image, "_preview_plates": plates,
    }


def _hamming1(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def recognize_video(path: str) -> Dict:
    start = time.time()
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise ValueError("Could not open video")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, round(fps / SAMPLE_FPS))
    if total and total / step > MAX_FRAMES:      # long video: spread samples out
        step = int(np.ceil(total / MAX_FRAMES))

    seen: Dict[str, Dict] = {}
    frames: Dict[int, np.ndarray] = {}           # best frame per plate, for the preview
    analyzed, index, last_thumb = 0, 0, None
    while analyzed < MAX_FRAMES:
        if not cap.grab():
            break
        if index % step == 0:
            ok, frame = cap.retrieve()
            if not ok:
                break
            thumb = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36)).astype(np.int16)
            if last_thumb is None or np.abs(thumb - last_thumb).mean() > 2.0:
                last_thumb = thumb
                analyzed += 1
                t = round(index / fps, 2)
                for p in read_frame(frame):
                    agg = seen.get(p["plate"])
                    if agg is None:
                        agg = seen[p["plate"]] = {**p, "frames_seen": 0, "video_time_s": t,
                                                  "_frame_index": index}
                    agg["frames_seen"] += 1
                    if p["score"] > agg["score"]:
                        agg.update({k: p[k] for k in ("raw_text", "confidence", "score",
                                                      "corrections", "bbox")})
                        agg["_frame_index"] = index
                    if agg["_frame_index"] == index:
                        frames[index] = frame
                # keep only frames that are still some plate's best view
                wanted = {a["_frame_index"] for a in seen.values()}
                for k in [k for k in frames if k not in wanted]:
                    del frames[k]
        index += 1
    cap.release()

    # Fold one-character misreads into the reading seen most often.
    ordered = sorted(seen.values(), key=lambda p: (p["frames_seen"], p["score"]), reverse=True)
    merged: List[Dict] = []
    for p in ordered:
        target = next((m for m in merged if m["kind"] == p["kind"] and _hamming1(m["plate"], p["plate"])), None)
        if target:
            target["frames_seen"] += p["frames_seen"]
            target["video_time_s"] = min(target["video_time_s"], p["video_time_s"])
        else:
            merged.append(p)

    plates = [p for p in merged
              if p["frames_seen"] >= MIN_FRAMES or p["confidence"] >= SINGLE_FRAME_CONFIDENCE
              or analyzed < 3]
    plates.sort(key=lambda p: p["video_time_s"])

    best_frame: Optional[np.ndarray] = None
    preview: List[Dict] = []
    if plates:
        top = max(plates, key=lambda p: p["frames_seen"])
        best_frame = frames.get(top["_frame_index"])
        preview = [p for p in plates if p["_frame_index"] == top["_frame_index"]]
    for p in plates:
        p.pop("score", None)
        p.pop("_frame_index", None)

    return {
        "source": "video", "frames_analyzed": analyzed,
        "duration_s": round(total / fps, 1) if total else None,
        "processing_ms": int((time.time() - start) * 1000),
        "plates": plates, "_frame": best_frame, "_preview_plates": preview,
    }
