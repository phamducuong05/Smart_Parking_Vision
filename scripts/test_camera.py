"""
Step 3: Test phone camera (Iriun / DroidCam) in OpenCV.

Usage:
    python scripts/test_camera.py                # Uses camera.source from config/config.json
    python scripts/test_camera.py 1              # Test camera index 1
    python scripts/test_camera.py http://192.168.1.5:4747/video
    python scripts/test_camera.py --scan         # List available camera indices (0..5)

Press 'q' or ESC in the video window to quit.
"""

import json
import sys
import time
from pathlib import Path
import cv2


CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.json"


def load_camera_source():
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg.get("camera", {}).get("source", 0)
    return 0


def parse_source(raw: str):
    return int(raw) if raw.isdigit() else raw


def scan_cameras(max_index: int = 5):
    print("Scanning camera indices 0..5...")
    found = []
    for idx in range(max_index + 1):
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
        if cap.isOpened():
            ret, frame = cap.read()
            if ret and frame is not None:
                h, w = frame.shape[:2]
                print(f"  [OK] Index {idx}: {w}x{h}")
                found.append(idx)
            cap.release()
    if not found:
        print("  No local cameras found. Make sure Iriun/DroidCam is running and connected.")
    return found


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--scan":
        scan_cameras()
        return

    source = parse_source(sys.argv[1]) if len(sys.argv) > 1 else load_camera_source()
    print(f"Opening camera source: {source!r}")

    if isinstance(source, int):
        cap = cv2.VideoCapture(source, cv2.CAP_DSHOW)
    else:
        cap = cv2.VideoCapture(source)

    if not cap.isOpened():
        print(f"ERROR: Could not open camera source {source!r}.")
        print("Tips:")
        print("  - Run: python scripts/test_camera.py --scan  to find your camera index.")
        print("  - Or pass DroidCam URL: python scripts/test_camera.py http://<phone-ip>:4747/video")
        sys.exit(1)

    prev_time = time.time()
    fps = 0.0
    print("Camera opened! Press 'q' or ESC in the video window to exit.")

    try:
        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                print("Warning: Failed to read frame...")
                time.sleep(0.2)
                continue

            now = time.time()
            dt = now - prev_time
            if dt > 0:
                fps = 0.9 * fps + 0.1 * (1.0 / dt) if fps > 0 else (1.0 / dt)
            prev_time = now

            h, w = frame.shape[:2]
            info = f"Source: {source} | {w}x{h} | FPS: {fps:.1f} | Press Q to quit"
            cv2.putText(frame, info, (15, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2, cv2.LINE_AA)

            cv2.imshow("Smart Parking - Step 3: Camera Test", frame)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
