"""
Step 5: Standalone slot detection (reference comparison) + MQTT publisher with OpenCV UI.

Usage:
    python scripts/test_detection_mqtt.py
    python scripts/test_detection_mqtt.py 1        # Override camera index / URL

Controls:
    r : Capture empty-lot reference image
    v : Toggle Warped / Raw camera view
    + : Increase diff threshold (+5)
    - : Decrease diff threshold (-5)
    q : Quit
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.pipeline import ParkingPipeline
from src.vision.camera import parse_camera_source


def main():
    cam_override = parse_camera_source(sys.argv[1]) if len(sys.argv) > 1 else None
    pipeline = ParkingPipeline(enable_mqtt=True, camera_source_override=cam_override)
    pipeline.start()

    view = "warped"
    print("============================================================")
    print("Step 5: Slot Detection + MQTT (Standalone OpenCV Preview)")
    print("  r : Chup anh mau bai trong (reference.jpg)")
    print("  v : Chuyen goc nhin Warped / Camera goc")
    print("  + / - : Tang / giam nguong phat hien (diff_threshold)")
    print("  q : Thoat")
    print("============================================================")

    try:
        while True:
            frame = pipeline.get_annotated_frame(view=view)
            cv2.imshow("Smart Parking - Step 5: Detection & MQTT", frame)

            key = cv2.waitKey(30) & 0xFF
            if key in (ord("q"), 27):
                break
            elif key == ord("r"):
                ok, msg = pipeline.capture_reference()
                print(f"[REF] {msg}")
            elif key == ord("v"):
                view = "raw" if view == "warped" else "warped"
                print(f"[VIEW] Switched to: {view}")
            elif key in (ord("+"), ord("=")):
                curr = int(pipeline.cfg["detector"]["diff_threshold"])
                updated = pipeline.update_detector_params(diff_threshold=curr + 5)
                print(f"[PARAM] diff_threshold = {updated['diff_threshold']}")
            elif key == ord("-"):
                curr = int(pipeline.cfg["detector"]["diff_threshold"])
                updated = pipeline.update_detector_params(diff_threshold=curr - 5)
                print(f"[PARAM] diff_threshold = {updated['diff_threshold']}")
    finally:
        pipeline.stop()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
