"""
Demo helper for time-dependent visitor passes (dummy data).

Shows the system answering "who is this, and are they allowed here RIGHT
NOW?" -- the same face goes YELLOW while the pass is valid and RED once it
expires or the visitor checks out.

Requires the API to be running (uvicorn app.main:app). Examples:

  # Issue a 2-minute pass for "Rahul" from a photo. Saves the QR as
  # visitor_pass_rahul.png; --open shows it so the guard app can scan it.
  python demo_visitor_pass.py create --name Rahul --photo path/to/face.jpg --minutes 2 --open

  # ...or snap the photo from the webcam (3 s countdown)
  python demo_visitor_pass.py create --name Rahul --webcam --minutes 2

  # Check a pass, or check the visitor out (-> RED on next recognition)
  python demo_visitor_pass.py status   <visitor_id>
  python demo_visitor_pass.py checkout <visitor_id>

  # Pipeline counters (decisions by reason, alerts sent vs. suppressed)
  python demo_visitor_pass.py metrics

NOTE: use a face that is NOT enrolled as a user (enrollments/ /
public.users). Known users are always GREEN and take precedence over
visitor passes.
"""

import argparse
import base64
import json
import subprocess
import sys
import time
from datetime import datetime, timezone

import requests

API = "http://127.0.0.1:8000"


def local(iso):
    if not iso:
        return "?"
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return dt.astimezone().strftime("%I:%M:%S %p").lstrip("0")


def webcam_photo():
    import cv2
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        sys.exit("Could not open the webcam (is another script using it?). Use --photo instead.")
    for i in (3, 2, 1):
        print(f"  taking photo in {i}...")
        end = time.time() + 1
        while time.time() < end:
            cap.read()
    ok, frame = cap.read()
    cap.release()
    if not ok:
        sys.exit("Could not read a frame from the webcam.")
    ok, buf = cv2.imencode(".jpg", frame)
    return buf.tobytes()


def create(args):
    if args.webcam:
        image = webcam_photo()
    elif args.photo:
        with open(args.photo, "rb") as f:
            image = f.read()
    else:
        sys.exit("Give --photo PATH or --webcam")

    res = requests.post(
        f"{API}/api/visitor/create",
        params={"name": args.name, "phone": args.phone, "valid_minutes": args.minutes},
        files={"file": ("visitor.jpg", image, "image/jpeg")},
        timeout=60,
    )
    data = res.json()
    if "error" in data:
        sys.exit(f"API error: {data['error']}")

    qr_path = args.qr_out or f"visitor_pass_{args.name.lower().replace(' ', '_')}.png"
    with open(qr_path, "wb") as f:
        f.write(base64.b64decode(data["qr_code"]))

    print(f"\n✅ Visitor pass issued for {args.name}")
    print(f"   visitor_id : {data['visitor_id']}")
    print(f"   valid until: {local(data['valid_till'])} ({args.minutes} min)")
    print(f"   QR pass    : {qr_path}  (scan it with the guard app's QR scanner)")
    if args.open:
        subprocess.run(["open", qr_path], check=False)   # macOS: opens in Preview
    print("\nWhat to expect on camera_stream.py:")
    print(f"   now            -> 🟡 YELLOW  {args.name} (pass valid)")
    print(f"   after {local(data['valid_till'])} -> 🔴 RED     {args.name} (pass expired)  [within ~3 s]")
    print(f"   or check out   -> 🔴 RED     {args.name} (checked out):")
    print(f"      python demo_visitor_pass.py checkout {data['visitor_id']}")


def status(args):
    data = requests.get(f"{API}/api/visitor/validate/{args.visitor_id}", timeout=10).json()
    print(json.dumps(data, indent=2))


def checkout(args):
    res = requests.post(f"{API}/api/visitor/checkout/{args.visitor_id}", timeout=10)
    if res.status_code == 404:
        sys.exit(f"No visitor pass with id {args.visitor_id}")
    print("Checked out. Current pass state:")
    status(args)


def show_metrics(_args):
    print(json.dumps(requests.get(f"{API}/api/metrics", timeout=10).json(), indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create", help="issue a visitor pass")
    c.add_argument("--name", default="Rahul")
    c.add_argument("--phone", default="9999999999")
    c.add_argument("--minutes", type=int, default=2)
    c.add_argument("--photo")
    c.add_argument("--webcam", action="store_true")
    c.add_argument("--qr-out", help="where to save the QR image (default visitor_pass_<name>.png)")
    c.add_argument("--open", action="store_true", help="open the QR image after creating it")
    c.set_defaults(fn=create)

    for name, fn in (("status", status), ("checkout", checkout)):
        s = sub.add_parser(name)
        s.add_argument("visitor_id")
        s.set_defaults(fn=fn)

    m = sub.add_parser("metrics")
    m.set_defaults(fn=show_metrics)

    args = p.parse_args()
    try:
        args.fn(args)
    except requests.ConnectionError:
        sys.exit(f"Cannot reach the API at {API} -- start it with: uvicorn app.main:app --reload")


if __name__ == "__main__":
    main()
