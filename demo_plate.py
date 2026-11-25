"""
Demo helper for vehicle number-plate recognition.

Requires the API to be running (uvicorn app.main:app). Examples:

  # Read plates from a photo or a video; saves the annotated frame
  python demo_plate.py read path/to/car.jpg
  python demo_plate.py read path/to/gate.mp4 --save gate_result.jpg

  # Register a known vehicle, or blacklist one (blacklisted -> RED alert)
  python demo_plate.py register "MH 12 AB 1234" --owner "Dr. Ragesh" --type Car
  python demo_plate.py blacklist "KA 02 MN 1826"
  python demo_plate.py unblacklist "KA 02 MN 1826"

  # Everything known or seen, with last-seen time
  python demo_plate.py list

The first read is slow: it loads the OCR model (and downloads it, ~100 MB,
the very first time).
"""

import argparse
import base64
import mimetypes
import os
import sys
from datetime import datetime

import requests

API = os.getenv("UWSD_API", "http://127.0.0.1:8000")
COLOR = {"REGISTERED": "\033[32m", "UNKNOWN": "\033[33m", "BLACKLISTED": "\033[31m"}
RESET = "\033[0m"


def _check(res):
    if not res.ok:
        try:
            detail = res.json().get("detail")
        except ValueError:
            detail = res.text
        sys.exit(f"Error {res.status_code}: {detail}")
    return res.json()


def cmd_read(args):
    mime = mimetypes.guess_type(args.file)[0] or "application/octet-stream"
    print(f"Reading plates in {args.file} ...")
    with open(args.file, "rb") as fh:
        r = _check(requests.post(f"{API}/api/plates/recognize",
                                 files={"file": (os.path.basename(args.file), fh, mime)}, timeout=900))
    where = (f"{r['frames_analyzed']} frames of {r['duration_s']}s video"
             if r["source"] == "video" else "photo")
    print(f"{where}, {r['processing_ms'] / 1000:.1f}s\n")
    if not r["plates"]:
        print("No number plate found.")
    for p in r["plates"]:
        reg = p["registration"]
        owner = f"  {p['owner']}" if p.get("owner") else ""
        seen = f"  seen in {p['frames_seen']} frames from {p['video_time_s']}s" if r["source"] == "video" else ""
        print(f"  {p['display']:<15} {COLOR[reg]}{reg:<11}{RESET} {p['confidence']:.0%}{owner}{seen}")
    if not r.get("logged"):
        print(f"\n(not saved to the database: {r.get('db_error')})")
    if r.get("annotated_image"):
        out = args.save or os.path.splitext(os.path.basename(args.file))[0] + "_plates.jpg"
        with open(out, "wb") as fh:
            fh.write(base64.b64decode(r["annotated_image"].split(",", 1)[1]))
        print(f"\nAnnotated frame saved to {out}")


def cmd_register(args):
    r = _check(requests.post(f"{API}/api/vehicles", json={
        "plate": args.plate, "owner": args.owner, "vehicle_type": args.type}, timeout=10))
    print(f"Registered {r['display']}")


def cmd_blacklist(args):
    r = _check(requests.post(f"{API}/api/vehicles/{args.plate.replace(' ', '')}/blacklist", timeout=10))
    print(f"{r['plate']} is now {r['registration']}")


def cmd_unblacklist(args):
    r = _check(requests.delete(f"{API}/api/vehicles/{args.plate.replace(' ', '')}/blacklist", timeout=10))
    print(f"{r['plate']} is now {r['registration']}")


def cmd_list(_args):
    rows = _check(requests.get(f"{API}/api/vehicles", timeout=10))
    if not rows:
        print("No vehicles yet.")
    for v in rows:
        reg = v["registration"]
        last = (datetime.fromisoformat(v["last_seen"]).astimezone().strftime("%d %b %H:%M")
                if v["last_seen"] else "never")
        print(f"  {v['display']:<15} {COLOR[reg]}{reg:<11}{RESET} {v.get('owner') or '-':<20} "
              f"seen {v['times_seen']}x, last {last}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("read"); p.add_argument("file"); p.add_argument("--save"); p.set_defaults(fn=cmd_read)
    p = sub.add_parser("register"); p.add_argument("plate"); p.add_argument("--owner")
    p.add_argument("--type", default="Car"); p.set_defaults(fn=cmd_register)
    p = sub.add_parser("blacklist"); p.add_argument("plate"); p.set_defaults(fn=cmd_blacklist)
    p = sub.add_parser("unblacklist"); p.add_argument("plate"); p.set_defaults(fn=cmd_unblacklist)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    args = parser.parse_args()
    try:
        args.fn(args)
    except requests.ConnectionError:
        sys.exit(f"Can't reach the API at {API} -- is uvicorn running?")


if __name__ == "__main__":
    main()
