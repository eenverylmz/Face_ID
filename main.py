"""Face_ID - webcam face verification lock with intruder capture.

On start, the owner has N seconds to be recognised. If not:
  1. the last camera frame is saved as evidence (intruders/),
  2. a JSON event is appended to logs/events.jsonl,
  3. the machine is locked or shut down.
"""

import argparse
import os
import sys
from datetime import datetime

# Must be set before TensorFlow is imported (via DeepFace) to take effect.
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

from guard import FaceGuard, log_event, respond  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))


def parse_args():
    p = argparse.ArgumentParser(description="Face verification lock with intruder capture.")
    p.add_argument("--reference", default=os.path.join(BASE, "references", "reference.jpg"),
                   help="photo of the authorised user")
    p.add_argument("--enroll", action="store_true",
                   help="take a reference photo from the webcam and exit")
    p.add_argument("--action", choices=["none", "lock", "shutdown"], default="none",
                   help="response when verification fails (default: none, for testing)")
    p.add_argument("--timeout", type=float, default=20.0,
                   help="seconds the owner has to be recognised (default: 20)")
    p.add_argument("--threshold", type=float, default=0.68,
                   help="ArcFace cosine distance threshold (lower = stricter)")
    p.add_argument("--anti-spoofing", action="store_true",
                   help="reject printed photos / screens (DeepFace anti-spoofing)")
    p.add_argument("--headless", action="store_true",
                   help="no preview window (use for autostart)")
    p.add_argument("--camera", type=int, default=0, help="camera index")
    p.add_argument("--evidence-dir", default=os.path.join(BASE, "intruders"))
    p.add_argument("--log", default=os.path.join(BASE, "logs", "events.jsonl"))
    return p.parse_args()


def open_camera(index):
    import cv2
    cap = cv2.VideoCapture(index)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    return cap


def enroll(args):
    import cv2
    cap = open_camera(args.camera)
    print("Look at the camera. Press SPACE to capture, Q to cancel.")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                sys.exit("[ERROR] Camera not available")
            cv2.imshow("enroll", frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord(" "):
                os.makedirs(os.path.dirname(args.reference), exist_ok=True)
                cv2.imwrite(args.reference, frame)
                print(f"[OK] Reference saved: {args.reference}")
                return
            if key == ord("q"):
                return
    finally:
        cap.release()
        cv2.destroyAllWindows()


def make_verifier(args):
    from deepface import DeepFace
    DeepFace.build_model("ArcFace")  # load once, up front

    def verify(frame):
        import cv2
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        kwargs = dict(img1_path=rgb, img2_path=args.reference,
                      model_name="ArcFace", enforce_detection=False)
        if args.anti_spoofing:
            kwargs["anti_spoofing"] = True
        try:
            result = DeepFace.verify(**kwargs)
            return result["distance"], True
        except ValueError as exc:
            if "spoof" in str(exc).lower():
                return None, False
            return None, True
        except Exception as exc:  # no face, decoding error, etc.
            print(f"[WARN] verify failed: {exc}")
            return None, True

    return verify


def make_preview(threshold):
    import cv2

    def show(frame, distance, granted):
        shown = frame.copy()
        if distance is None:
            color, label = (0, 0, 255), "NO FACE"
        elif granted:
            color, label = (0, 255, 0), "MATCH"
        elif distance < threshold:
            color, label = (0, 255, 255), "CHECKING"
        else:
            color, label = (0, 0, 255), "NO MATCH"
        text = label if distance is None else f"{label}  d={distance:.3f}"
        cv2.putText(shown, text, (20, 460), cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 2)
        cv2.imshow("Face_ID", shown)
        cv2.waitKey(1)

    return show


def save_evidence(frame, evidence_dir):
    if frame is None:
        return None
    import cv2
    os.makedirs(evidence_dir, exist_ok=True)
    path = os.path.join(evidence_dir, f"intruder_{datetime.now():%Y%m%d_%H%M%S}.jpg")
    cv2.imwrite(path, frame)
    return path


def main():
    args = parse_args()
    if args.enroll:
        enroll(args)
        return

    if not os.path.isfile(args.reference):
        sys.exit(f"[ERROR] Reference photo not found: {args.reference}\n"
                 f"        Run: python main.py --enroll")

    cap = open_camera(args.camera)

    def read_frame():
        ok, frame = cap.read()
        return frame if ok else None

    guard = FaceGuard(
        read_frame=read_frame,
        verify=make_verifier(args),
        threshold=args.threshold,
        timeout=args.timeout,
        on_frame=None if args.headless else make_preview(args.threshold),
    )

    try:
        verdict = guard.run()
    finally:
        cap.release()
        if not args.headless:
            import cv2
            cv2.destroyAllWindows()

    if verdict.granted:
        log_event(args.log, verdict, None, "none")
        print(f"[OK] Access granted (distance {verdict.distance:.3f})")
        return

    evidence = save_evidence(verdict.frame, args.evidence_dir)
    event = log_event(args.log, verdict, evidence, args.action)
    print(f"[ALERT] Access denied ({event['reason']}). Evidence: {evidence}. Action: {args.action}")
    respond(args.action)


if __name__ == "__main__":
    main()
