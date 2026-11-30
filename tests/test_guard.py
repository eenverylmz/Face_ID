import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from guard import FaceGuard, log_event, response_command  # noqa: E402


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make_guard(frames, results, timeout=5.0):
    clock = FakeClock()
    frames = iter(frames)
    results = iter(results)
    return FaceGuard(
        read_frame=lambda: next(frames, "frame"),
        verify=lambda f: next(results, (0.9, True)),
        threshold=0.68, timeout=timeout, check_interval=1.0,
        camera_grace=1.0, clock=clock, sleep=clock.sleep,
    )


def test_owner_is_granted():
    v = make_guard(["f1", "f2"], [(0.9, True), (0.3, True)]).run()
    assert v.granted and v.reason == "match" and v.distance == 0.3


def test_stranger_times_out_and_keeps_evidence_frame():
    v = make_guard(["f"] * 10, [(0.9, True)] * 10).run()
    assert not v.granted and v.reason == "timeout" and v.frame == "f"


def test_no_face_detected_times_out():
    v = make_guard(["f"] * 10, [(None, True)] * 10).run()
    assert not v.granted and v.reason == "timeout"


def test_spoofed_photo_is_denied():
    v = make_guard(["f"] * 10, [(None, False)] * 10).run()
    assert not v.granted and v.reason == "spoof"


def test_unplugged_camera_fails_secure():
    v = make_guard([None] * 100, []).run()
    assert not v.granted and v.reason == "camera_error"


def test_log_is_json_lines(tmp_path):
    v = make_guard(["f"] * 10, [(0.9, True)] * 10).run()
    path = tmp_path / "events.jsonl"
    log_event(str(path), v, "intruders/x.jpg", "shutdown")
    log_event(str(path), v, "intruders/y.jpg", "shutdown")
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    event = json.loads(lines[0])
    assert event["event"] == "access_denied" and event["action"] == "shutdown"


def test_response_commands():
    assert response_command("none", "Linux") is None
    assert response_command("shutdown", "Linux") == ["systemctl", "poweroff"]
    assert response_command("lock", "Windows")[0] == "rundll32.exe"
