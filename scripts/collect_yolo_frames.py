"""
Phase 2 (Optional) Helper: Collect warped top-down images for training YOLO11n (class: 'car').

Usage:
    python scripts/collect_yolo_frames.py
    python scripts/collect_yolo_frames.py 1

Controls:
    SPACE : Save current warped frame into data/yolo_dataset/images/
    q     : Quit
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.vision.camera import parse_camera_source
from src.vision.warp import ArucoWarper


def main():
    cfg = load_config()
    source = parse_camera_source(sys.argv[1]) if len(sys.argv) > 1 else cfg["camera"]["source"]

    cap = cv2.VideoCapture(source, cv2.CAP_DSHOW) if isinstance(source, int) else cv2.VideoCapture(source)
    if not cap.isOpened():
        print(f"ERROR: Cannot open camera {source!r}")
        sys.exit(1)

    warper = ArucoWarper(cfg["warp"]["width"], cfg["warp"]["height"])
    out_dir = PROJECT_ROOT / "data" / "yolo_dataset" / "images"
    out_dir.mkdir(parents=True, exist_ok=True)

    saved = 0
    print("Press SPACE to save a warped frame for YOLO11n training, or 'q' to quit.")

    try:
        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                continue

            res = warper.detect_and_warp(frame)
            if res.all_found and res.warped is not None:
                vis = res.warped.copy()
                cv2.putText(
                    vis,
                    f"Saved: {saved} | SPACE: Save frame | Q: Quit",
                    (12, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 0),
                    2,
                    cv2.LINE_AA,
                )
                cv2.imshow("Phase 2 - Collect Warped YOLO Frames", vis)
            else:
                raw_vis = warper.draw_markers(frame, res)
                cv2.putText(
                    raw_vis,
                    f"Waiting for all 4 ArUco markers (missing: {res.missing_ids})",
                    (12, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 120, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.imshow("Phase 2 - Collect Warped YOLO Frames", raw_vis)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if key == ord(" ") and res.all_found and res.warped is not None:
                fname = out_dir / f"lot_{int(time.time() * 1000)}.jpg"
                cv2.imwrite(str(fname), res.warped)
                saved += 1
                print(f"[SAVED] {fname}")
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
