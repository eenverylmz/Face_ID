# Face_ID: Face Verification Lock with Intruder Capture

A Python tool that runs at login and checks the person in front of the webcam against the owner's reference photo. If the owner isn't recognised within a set time, it acts like a small endpoint-security control:

1. **Detect:** ArcFace face verification (DeepFace) on live webcam frames. Optional anti-spoofing rejects printed photos and phone screens.
2. **Collect evidence:** saves the intruder's photo with a timestamp to `intruders/`.
3. **Log:** appends a structured JSON event to `logs/events.jsonl` that a SIEM can ingest (Wazuh, ELK, Splunk).
4. **Respond:** locks the session or shuts the machine down.

It is **fail-secure**: if the camera is unplugged or covered, access is denied instead of granted.

## Install

Use **Python 3.10–3.12**. On newer versions pip may only find TensorFlow pre-releases.

```bash
git clone https://github.com/eenverylmz/Face_ID.git && cd Face_ID
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# DeepFace pulls in a headless OpenCV build (no windows). Swap it for one with GUI support:
pip uninstall -y opencv-python opencv-python-headless opencv-contrib-python-headless
pip install opencv-contrib-python
```

No Python 3.12 on your system? `uv venv --python 3.12 .venv` downloads one automatically.

## Usage

```bash
# 1. Save your reference photo (press SPACE)
python main.py --enroll

# 2. Test run with a preview window and no response action
python main.py

# 3. Real mode: no window, shut down on failure, block photo/screen spoofing
python main.py --headless --action shutdown --anti-spoofing
```

| Option | Default | Description |
|---|---|---|
| `--action` | `none` | `none`, `lock` or `shutdown` when verification fails |
| `--timeout` | `20` | seconds the owner has to be recognised |
| `--threshold` | `0.68` | ArcFace distance threshold (lower = stricter) |
| `--anti-spoofing` | off | reject printed photos and screens |
| `--headless` | off | no preview window (for autostart) |

## Run at login (Linux)

Edit the paths in `autostart/face-id.desktop`, then:

```bash
cp autostart/face-id.desktop ~/.config/autostart/
```

On Windows, create a Task Scheduler task with the trigger *At log on* that runs the same command.

> Test with `--action lock` first. A wrong threshold combined with `--action shutdown` can lock you out of your own machine.

## Event log and SIEM integration

Each attempt writes one JSON line:

```json
{"timestamp": "2026-11-30T09:12:44+00:00", "app": "face_id", "host": "lenovo", "user": "enver",
 "event": "access_denied", "reason": "timeout", "distance": 0.8123, "elapsed_s": 20.0,
 "evidence": "intruders/intruder_20261130_121244.jpg", "action": "shutdown"}
```

`reason` is one of `match`, `timeout`, `spoof`, `camera_error`.

To forward events to **Wazuh**, add this to the agent's `ossec.conf`:

```xml
<localfile>
  <log_format>json</log_format>
  <location>/home/YOUR_USER/Face_ID/logs/events.jsonl</location>
</localfile>
```

## Project layout

```
Face_ID/
├── main.py            # CLI: enroll, camera, DeepFace, preview, evidence
├── guard.py           # decision logic, JSON logging, OS response (no ML deps, unit-tested)
├── tests/             # pytest suite using a fake camera and a fake clock
├── autostart/         # Linux autostart entry
└── references/        # your reference photo (git-ignored)
```

Run the tests with `pytest -q`.

## Limitations

- This is a second layer on top of the OS login, not a replacement for it. Someone who can boot another OS or kill the process before the timeout can bypass it.
- Webcam-based anti-spoofing is weaker than IR depth sensors such as Windows Hello.
- Reference photos and intruder images are biometric data. They are git-ignored and stay on the local machine.

## Troubleshooting

- **`The function is not implemented. Rebuild the library with ... GTK+`**: a headless OpenCV build is active. Run the two OpenCV commands from *Install* again. Without GUI support the tool still works: `--enroll` captures after a 3-second countdown and verification runs headless.
- **TensorFlow / Keras import errors:** recreate the venv with Python 3.12.

## License

MIT
