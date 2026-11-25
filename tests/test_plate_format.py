"""Tests for the Indian plate rules. Run: python -m pytest tests/ (or python tests/test_plate_format.py)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.plate_format import format_plate, parse_plate  # noqa: E402


def check(raw, plate, display=None):
    match = parse_plate(raw)
    assert match is not None, f"{raw!r} should parse"
    assert match.plate == plate, f"{raw!r} -> {match.plate}, expected {plate}"
    if display:
        assert match.display == display, f"{raw!r} -> {match.display!r}"
    return match


def test_clean_plates():
    check("MH12AB1234", "MH12AB1234", "MH12 AB 1234")
    check("KA 02 MN 1826", "KA02MN1826", "KA02 MN 1826")
    check("rj-14-cd-5678", "RJ14CD5678")


def test_single_letter_series_and_short_numbers():
    check("RJ14C1234", "RJ14C1234", "RJ14 C 1234")
    check("MH12ABC123", "MH12ABC123")


def test_ocr_confusions_are_fixed_by_position():
    # 0/O in the state, O/0 in the district, 8/B in the series, S/5 in the number
    assert check("0D02AB1234", "OD02AB1234").corrections == 1
    assert check("MHI2AB1234", "MH12AB1234").corrections == 1
    assert check("MH128B1234", "MH12BB1234").corrections == 1
    assert check("MH12AB12S4", "MH12AB1254").corrections == 1
    check("DLO3CAB1234".replace("O", "0"), "DL03CAB1234")


def test_delhi_format():
    check("DL3CAB1234", "DL3CAB1234", "DL3C AB 1234")


def test_bharat_series():
    check("22BH1234AA", "22BH1234AA", "22 BH 1234 AA")
    check("22 8H 1234 A", "22BH1234A")


def test_ind_prefix_stripped():
    check("INDMH12AB1234", "MH12AB1234")


def test_rejects_non_plates():
    for raw in ["", "HELLO", "PARKING", "12345678", "ZZ12AB1234", "MH00AB1234",
                "MH12AB0000", "OPENSUNDAY", "ABCDEFGHIJK"]:
        assert parse_plate(raw) is None, f"{raw!r} should be rejected"


def test_too_many_corrections_rejected():
    # Every character in the wrong class: not a plate, just noise.
    assert parse_plate("0812ABCDEF") is None


def test_format_plate():
    assert format_plate("mh 12 ab 1234") == "MH12AB1234"
    assert format_plate("not a plate") is None


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")
