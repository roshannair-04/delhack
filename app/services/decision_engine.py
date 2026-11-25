"""
Recognition decision: who is this person, and are they authorized RIGHT NOW?

    GREEN   known user (public.users)
    YELLOW  recognised visitor whose pass is valid at this moment
    RED     recognised visitor whose pass is expired / not yet valid /
            checked out  -- OR -- nobody recognised at all

Every decision carries a machine-readable `reason` and a human `detail`
string, which flow unchanged to the realtime dashboard, mobile app, email
and push responders.
"""

import os
from datetime import datetime

from sqlalchemy import text

from app.services.visitor_pass import (
    VALID, as_naive_utc, describe, iso_utc, pass_state, utc_now,
)

# Cosine-similarity cut-off for a match. Default unchanged (0.3); see
# PROJECT_GUIDE.md issue #2 -- tune via FACE_MATCH_THRESHOLD after testing.
THRESHOLD = float(os.getenv("FACE_MATCH_THRESHOLD", "0.3"))

# How many nearest visitor records to consider. A returning visitor has one
# row per pass, so the closest row might be an old, expired pass.
VISITOR_CANDIDATES = 5


def _vector_param(embedding) -> str:
    return str(embedding.tolist() if hasattr(embedding, "tolist") else embedding)


async def find_match(table, embedding, db):
    result = await db.execute(
        text(f"""
        SELECT id, name,
               1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
        FROM {table}
        WHERE embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:embedding AS vector)
        LIMIT 1;
        """),
        {"embedding": _vector_param(embedding)}
    )

    row = result.first()
    return row._mapping if row else None


async def find_visitor_matches(embedding, db, limit=VISITOR_CANDIDATES):
    # Deliberately NOT filtered by validity in SQL: we want to recognise
    # Rahul even after his pass expires, so we can say "Rahul, expired"
    # instead of "unknown person".
    result = await db.execute(
        text("""
        SELECT id, name, valid_from, valid_to, checked_out,
               1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
        FROM visitor.visitors
        WHERE embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:embedding AS vector)
        LIMIT :limit;
        """),
        {"embedding": _vector_param(embedding), "limit": limit}
    )
    return [row._mapping for row in result]


def pick_visitor_pass(matches, now):
    """Choose which pass applies to the recognised visitor.

    The closest match decides WHO it is. Among that person's pass records
    (same name, above threshold) a currently valid pass wins; otherwise the
    most recent pass is reported (so a returning visitor with an old
    expired pass and a new valid one is correctly YELLOW).
    Returns (row, state) or (None, None).
    """
    above = [m for m in matches if m["similarity"] > THRESHOLD]
    if not above:
        return None, None

    person = above[0]["name"]
    passes = [(m, pass_state(m["valid_from"], m["valid_to"], m["checked_out"], now))
              for m in above if m["name"] == person]

    for row, state in passes:
        if state == VALID:
            return row, state

    return max(passes, key=lambda p: as_naive_utc(p[0]["valid_to"]) or datetime.min)


async def classify_face(embedding, db):

    # 🟢 GREEN — known users
    user = await find_match("public.users", embedding, db)
    if user and user["similarity"] > THRESHOLD:
        return {
            "status": "GREEN",
            "identity": user["name"],
            "confidence": float(user["similarity"]),
            "category": "user",
            "reason": "KNOWN_USER",
            "detail": "Registered member",
        }

    # 🟡 / 🔴 — visitors: identity AND time-based authorization
    matches = await find_visitor_matches(embedding, db)
    visitor, state = pick_visitor_pass(matches, utc_now())
    if visitor is not None:
        return {
            "status": "YELLOW" if state == VALID else "RED",
            "identity": visitor["name"],
            "confidence": float(visitor["similarity"]),
            "category": "visitor",
            "reason": state,
            "detail": describe(state, visitor["valid_from"], visitor["valid_to"]),
            "visitor_id": str(visitor["id"]),
            "valid_from": iso_utc(visitor["valid_from"]),
            "valid_until": iso_utc(visitor["valid_to"]),
        }

    # 🔴 RED — unknown
    return {
        "status": "RED",
        "identity": None,
        "confidence": 0.0,
        "category": "unknown",
        "reason": "UNKNOWN",
        "detail": "Person not recognised",
    }
