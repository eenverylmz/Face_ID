"""Core decision logic for Face_ID.

Kept free of OpenCV/DeepFace imports so it can be unit-tested with fakes.
"""

from __future__ import annotations

import json
import os
import platform
import socket
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional


@dataclass
class Verdict:
    granted: bool
    reason: str            # "match", "timeout", "camera_error", "spoof"
    distance: Optional[float]
    elapsed: float
    frame: object = None   # last frame seen (for evidence), may be None


class FaceGuard:
    """Watches the camera until the owner is verified or the timeout expires.

    read_frame()      -> frame or None
    verify(frame)     -> (distance: float | None, is_real: bool)
    """

    def __init__(
        self,
        read_frame: Callable[[], object],
        verify: Callable[[object], tuple],
        threshold: float = 0.68,
        timeout: float = 20.0,
        check_interval: float = 1.0,
        camera_grace: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        on_frame: Optional[Callable[[object, Optional[float], bool], None]] = None,
    ):
        self.read_frame = read_frame
        self.verify = verify
        self.threshold = threshold
        self.timeout = timeout
        self.check_interval = check_interval
        self.camera_grace = camera_grace
        self.clock = clock
        self.sleep = sleep
        self.on_frame = on_frame

    def run(self) -> Verdict:
        start = self.clock()
        last_frame = None
        last_distance = None
        spoof_seen = False
        camera_fail_since = None

        while True:
            elapsed = self.clock() - start
            if elapsed >= self.timeout:
                reason = "spoof" if spoof_seen else "timeout"
                return Verdict(False, reason, last_distance, elapsed, last_frame)

            frame = self.read_frame()
            if frame is None:
                # Fail-secure: an unplugged/covered camera must not unlock the machine.
                camera_fail_since = camera_fail_since or self.clock()
                if self.clock() - camera_fail_since >= self.camera_grace:
                    return Verdict(False, "camera_error", None, elapsed, last_frame)
                self.sleep(0.2)
                continue
            camera_fail_since = None
            last_frame = frame

            distance, is_real = self.verify(frame)
            matched = distance is not None and distance < self.threshold
            if distance is not None:
                last_distance = distance
            if self.on_frame:
                self.on_frame(frame, distance, matched and is_real)

            if matched and is_real:
                return Verdict(True, "match", distance, self.clock() - start, frame)
            if not is_real:
                spoof_seen = True

            self.sleep(self.check_interval)


def log_event(log_path: str, verdict: Verdict, evidence_path: Optional[str], action: str) -> dict:
    """Append one JSON line per event. Format is SIEM-friendly (Wazuh/ELK/Splunk)."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "app": "face_id",
        "host": socket.gethostname(),
        "user": os.environ.get("USER") or os.environ.get("USERNAME") or "unknown",
        "event": "access_granted" if verdict.granted else "access_denied",
        "reason": verdict.reason,
        "distance": None if verdict.distance is None else round(verdict.distance, 4),
        "elapsed_s": round(verdict.elapsed, 2),
        "evidence": evidence_path,
        "action": action,
    }
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    return event


def response_command(action: str, system: Optional[str] = None) -> Optional[list]:
    """Return the OS command for the response action, or None for 'none'."""
    system = system or platform.system()
    if action == "none":
        return None
    if action == "lock":
        return {
            "Linux": ["loginctl", "lock-session"],
            "Windows": ["rundll32.exe", "user32.dll,LockWorkStation"],
            "Darwin": ["pmset", "displaysleepnow"],
        }.get(system)
    if action == "shutdown":
        return {
            "Linux": ["systemctl", "poweroff"],
            "Windows": ["shutdown", "/s", "/t", "0"],
            "Darwin": ["osascript", "-e", 'tell app "System Events" to shut down'],
        }.get(system)
    raise ValueError(f"unknown action: {action}")


def respond(action: str) -> None:
    cmd = response_command(action)
    if cmd:
        subprocess.run(cmd, check=False)
