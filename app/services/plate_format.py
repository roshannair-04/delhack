"""
Indian number-plate rules: clean up raw OCR text into a valid plate.

OCR on plates makes predictable mistakes -- "0" for "O", "8" for "B",
"5" for "S" -- and reads the plate as one or more fragments ("MH12",
"AB1234"). Every plate segment has a fixed character class, so a misread
can be fixed by position:

    MH 12 AB 1234        state (2 letters) · district (1-2 digits)
                         · series (0-3 letters) · number (1-4 digits)
    22 BH 1234 AA        Bharat series: year · "BH" · number · letters

parse_plate() tries every way of splitting the text into those segments,
fixes characters that are in the wrong class for their segment, and
keeps the split that needed the fewest fixes. Text that can't be made
into a plausible plate (e.g. a shop sign) returns None.

Pure Python with no dependencies, so it can be unit-tested without the
OCR models (see tests/test_plate_format.py).
"""

import re
from dataclasses import dataclass
from itertools import product
from typing import Dict, List, Optional

STATE_CODES = {
    "AN", "AP", "AR", "AS", "BR", "CG", "CH", "DD", "DL", "DN", "GA", "GJ",
    "HP", "HR", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP",
    "MZ", "NL", "OD", "OR", "PB", "PY", "RJ", "SK", "TN", "TR", "TS", "UK",
    "UA", "UP", "WB",
}

# Digits OCR commonly produces where a letter belongs, and the reverse.
_DIGIT_AS_LETTER: Dict[str, List[str]] = {
    "0": ["O", "D", "Q"], "1": ["I"], "2": ["Z"], "4": ["A"],
    "5": ["S"], "6": ["G"], "7": ["T"], "8": ["B"],
}
_LETTER_AS_DIGIT: Dict[str, str] = {
    "O": "0", "D": "0", "Q": "0", "U": "0", "I": "1", "L": "1", "J": "1",
    "Z": "2", "A": "4", "S": "5", "G": "6", "T": "7", "B": "8",
}

# A plate needs this many fixes or fewer; above it, it's probably not a plate.
MAX_CORRECTIONS = 3
_MIN_LEN, _MAX_LEN = 8, 11


@dataclass(frozen=True)
class PlateMatch:
    plate: str          # canonical, no spaces: "MH12AB1234"
    display: str        # human format: "MH12 AB 1234"
    kind: str           # "standard" or "bh"
    corrections: int    # characters changed to fit the format


def clean_text(raw: str) -> str:
    """Uppercase and drop everything that isn't A-Z or 0-9."""
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())


def _to_digits(segment: str):
    """Force a segment to digits. Returns (fixed, n_changes) or None."""
    out, changes = [], 0
    for ch in segment:
        if ch.isdigit():
            out.append(ch)
        elif ch in _LETTER_AS_DIGIT:
            out.append(_LETTER_AS_DIGIT[ch])
            changes += 1
        else:
            return None
    return "".join(out), changes


def _to_letters(segment: str):
    """Force a segment to letters (first look-alike). (fixed, n) or None."""
    out, changes = [], 0
    for ch in segment:
        if ch.isalpha():
            out.append(ch)
        elif ch in _DIGIT_AS_LETTER:
            out.append(_DIGIT_AS_LETTER[ch][0])
            changes += 1
        else:
            return None
    return "".join(out), changes


def _to_state(segment: str):
    """Turn a 2-char segment into a real state code with the fewest fixes."""
    options = []
    for ch in segment:
        if ch.isalpha():
            options.append([(ch, 0)])
        elif ch in _DIGIT_AS_LETTER:
            options.append([(alt, 1) for alt in _DIGIT_AS_LETTER[ch]])
        else:
            return None
    best = None
    for combo in product(*options):
        code = "".join(c for c, _ in combo)
        cost = sum(n for _, n in combo)
        if code in STATE_CODES and (best is None or cost < best[1]):
            best = (code, cost)
    return best


def _parse_standard(text: str) -> Optional[PlateMatch]:
    best = None  # (score, corrections, PlateMatch)
    for d_len in (2, 1):
        for n_len in (4, 3, 2, 1):
            s_len = len(text) - 2 - d_len - n_len
            if not 0 <= s_len <= 3:
                continue
            state = _to_state(text[:2])
            district = _to_digits(text[2:2 + d_len])
            series = _to_letters(text[2 + d_len:2 + d_len + s_len])
            number = _to_digits(text[len(text) - n_len:])
            if None in (state, district, series, number):
                continue
            if int(district[0]) == 0 or int(number[0]) == 0:
                continue
            corrections = state[1] + district[1] + series[1] + number[1]
            # Prefer the common shape: 2-digit district, 4-digit number,
            # 1-3 letter series. Delhi ("DL 3C AB 1234") uses 1 digit.
            penalty = 2 * (4 - n_len)
            if d_len == 1 and state[0] != "DL":
                penalty += 1
            if s_len == 0:
                penalty += 1
            score = corrections + penalty
            st, di, se, nu = state[0], district[0], series[0], number[0]
            if st == "DL" and d_len == 1 and len(se) >= 2:
                display = f"DL{di}{se[0]} {se[1:]} {nu}"
            else:
                display = f"{st}{di} {se} {nu}" if se else f"{st}{di} {nu}"
            match = PlateMatch(st + di + se + nu, display, "standard", corrections)
            if best is None or (score, corrections) < (best[0], best[1]):
                best = (score, corrections, match)
    return best[2] if best else None


def _parse_bh(text: str) -> Optional[PlateMatch]:
    if len(text) not in (9, 10):
        return None
    year = _to_digits(text[:2])
    bh = _to_letters(text[2:4])
    number = _to_digits(text[4:8])
    tail = _to_letters(text[8:])
    if None in (year, bh, number, tail) or bh[0] != "BH":
        return None
    corrections = year[1] + bh[1] + number[1] + tail[1]
    plate = year[0] + "BH" + number[0] + tail[0]
    return PlateMatch(plate, f"{year[0]} BH {number[0]} {tail[0]}", "bh", corrections)


def parse_plate(raw: str) -> Optional[PlateMatch]:
    """Best valid Indian plate reading of `raw`, or None if it isn't one."""
    text = clean_text(raw)
    # The hologram strip's "IND" often gets read as part of the plate.
    candidates = [text]
    if text.startswith("IND") and len(text) - 3 >= _MIN_LEN:
        candidates.append(text[3:])

    best = None
    for cand in candidates:
        if not _MIN_LEN <= len(cand) <= _MAX_LEN:
            continue
        for match in (_parse_bh(cand), _parse_standard(cand)):
            if match and match.corrections <= MAX_CORRECTIONS:
                if best is None or match.corrections < best.corrections:
                    best = match
    return best


def format_plate(raw: str) -> Optional[str]:
    """Canonical plate ("MH12AB1234") for user input, or None if invalid."""
    match = parse_plate(raw)
    return match.plate if match else None
