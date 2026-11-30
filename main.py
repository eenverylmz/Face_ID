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


def gui_available():
    """False when OpenCV was built without GUI support (e.g. a *-headless wheel)."""
    import platform
    import cv2
    if platform.system() == "Linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False  # no display (SSH, early boot): probing would abort the process
    try:
        cv2.namedWindow("_probe")
        cv2.destroyWindow("_probe")
        return True
    except cv2.error:
        return False


def close_windows():
    import cv2
    try:
        cv2.destroyAllWindows()
    except cv2.error:
        pass


def save_reference(frame, path):
    import cv2
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cv2.imwrite(path, frame)
    print(f"[OK] Reference saved: {path}")


def enroll(args):
    import time
    import cv2
    cap = open_camera(args.camera)
    try:
        if not gui_available():
            print("[WARN] OpenCV has no GUI support, capturing without preview.")
            print("       Look at the camera, taking the photo in 3 seconds...")
            end = time.monotonic() + 3
            frame = None
            while time.monotonic() < end:  # keep reading so auto-exposure settles
                ok, f = cap.read()
                if ok:
                    frame = f
            if frame is None:
                sys.exit("[ERROR] Camera not available")
            save_reference(frame, args.reference)
            return

        print("Look at the camera. Press SPACE to capture, Q to cancel.")
        while True:
            ok, frame = cap.read()
            if not ok:
                sys.exit("[ERROR] Camera not available")
            cv2.imshow("enroll", frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord(" "):
                save_reference(frame, args.reference)
                return
            if key == ord("q"):
                return
    finally:
        cap.release()
        close_windows()


def make_verifier(args):
    from deepface import DeepFace
    DeepFace.build_model("ArcFace")  # load once, up front

    # The reference itself must contain a detectable face.
    try:
        DeepFace.extract_faces(img_path=args.reference, enforce_detection=True)
    except ValueError:
        sys.exit(f"[ERROR] No face found in {args.reference}. Run --enroll again.")

    def verify(frame):
        # enforce_detection=True is a security requirement: with False, DeepFace
        # embeds the whole image when no face is found, and two face-less images
        # (covered camera vs. blank reference) can score as a "match".
        # Frames are passed as BGR numpy arrays, which is what DeepFace expects.
        kwargs = dict(img1_path=frame, img2_path=args.reference,
                      model_name="ArcFace", enforce_detection=True)
        if args.anti_spoofing:
            kwargs["anti_spoofing"] = True
        try:
            result = DeepFace.verify(**kwargs)
            return result["distance"], True
        except ValueError as exc:
            if "spoof" in str(exc).lower():
                return None, False
            return None, True   # no face in frame: never counts as a match
        except Exception as exc:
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

    if not args.headless and not gui_available():
        print("[WARN] OpenCV has no GUI support, running headless. See README > Troubleshooting.")
        args.headless = True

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
        close_windows()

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
