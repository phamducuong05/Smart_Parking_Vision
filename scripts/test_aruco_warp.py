"""
Step 4: Test ArUco detection, top-down warping, AND calibrate the 4 slot rectangles visually.

Usage:
    python scripts/test_aruco_warp.py        # Uses camera.source from config/config.json
    python scripts/test_aruco_warp.py 1      # Override camera index / URL

Controls (in OpenCV window):
    c : Start calibrating 4 slot boxes with mouse (drag 4 rectangles: Slot 1 -> Slot 4)
    s : Save current 4 slot rectangles into config/config.json
    r : Save current warped frame as empty-lot reference (data/reference.jpg)
    q : Quit
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config, resolve_project_path, save_config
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
    slots = [list(r) for r in cfg["slots"]]
    ref_path = resolve_project_path(cfg["detector"]["reference_image"])

    calibrating = False
    new_slots: list[list[int]] = []
    dragging = False
    drag_start = (0, 0)
    drag_curr = (0, 0)

    win_raw = "Step 4 - Camera Goc (ArUco)"
    win_warp = "Step 4 - Anh Da Duoi Thang (Warped)"
    cv2.namedWindow(win_raw)
    cv2.namedWindow(win_warp)

    def on_mouse(event, x, y, flags, param):
        nonlocal dragging, drag_start, drag_curr, calibrating, slots, new_slots
        if not calibrating:
            return
        if event == cv2.EVENT_LBUTTONDOWN:
            dragging = True
            drag_start = (x, y)
            drag_curr = (x, y)
        elif event == cv2.EVENT_MOUSEMOVE and dragging:
            drag_curr = (x, y)
        elif event == cv2.EVENT_LBUTTONUP and dragging:
            dragging = False
            x1, y1 = min(drag_start[0], x), min(drag_start[1], y)
            x2, y2 = max(drag_start[0], x), max(drag_start[1], y)
            if (x2 - x1) >= 20 and (y2 - y1) >= 20:
                new_slots.append([x1, y1, x2 - x1, y2 - y1])
                print(f"[CALIB] Slot {len(new_slots)} = {[x1, y1, x2 - x1, y2 - y1]}")
                if len(new_slots) == 4:
                    slots = list(new_slots)
                    calibrating = False
                    print("[CALIB] Done 4 slots! Press 's' to save into config/config.json.")

    cv2.setMouseCallback(win_warp, on_mouse)

    print("============================================================")
    print("Step 4: ArUco Detection + Warp + Slot Calibration")
    print("  c : Ke lai 4 o do xe bang chuot tren cua so Warped (O 1 -> O 4)")
    print("  s : Luu toa do 4 o do vao config/config.json")
    print("  r : Chup luu anh mau bai trong (data/reference.jpg)")
    print("  q : Thoat")
    print("============================================================")

    last_warped = None
    try:
        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                continue

            res = warper.detect_and_warp(frame)
            raw_vis = warper.draw_markers(frame, res)
            status = (
                "ArUco: 4/4 OK"
                if res.all_found
                else f"Missing IDs: {res.missing_ids}"
            )
            cv2.putText(
                raw_vis,
                status,
                (15, 35),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.85,
                (0, 255, 0) if res.all_found else (0, 120, 255),
                2,
                cv2.LINE_AA,
            )
            cv2.imshow(win_raw, raw_vis)

            if res.all_found and res.warped is not None:
                last_warped = res.warped.copy()
                warp_vis = res.warped.copy()
                draw_list = new_slots if calibrating else slots
                for idx, (x, y, w, h) in enumerate(draw_list):
                    cv2.rectangle(warp_vis, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    cv2.putText(
                        warp_vis,
                        f"O {idx + 1}",
                        (x + 8, y + 26),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.75,
                        (0, 255, 0),
                        2,
                        cv2.LINE_AA,
                    )
                if calibrating:
                    if dragging:
                        cv2.rectangle(warp_vis, drag_start, drag_curr, (0, 255, 255), 2)
                    cv2.putText(
                        warp_vis,
                        f"Ke chuot ve O {len(new_slots) + 1}/4...",
                        (15, 30),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.75,
                        (0, 255, 255),
                        2,
                        cv2.LINE_AA,
                    )
                else:
                    cv2.putText(
                        warp_vis,
                        "c: Ve lai 4 o | s: Luu config | r: Chup anh mau | q: Thoat",
                        (12, warp_vis.shape[0] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        (255, 255, 255),
                        2,
                        cv2.LINE_AA,
                    )
                cv2.imshow(win_warp, warp_vis)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            elif key == ord("c"):
                calibrating = True
                new_slots = []
                print("[CALIB] Drag mouse on Warped window to draw Slot 1 -> Slot 4.")
            elif key == ord("s"):
                cfg["slots"] = slots
                cfg["camera"]["source"] = source
                save_config(cfg)
                print(f"[SAVED] Updated slots & camera source in config/config.json: {slots}")
            elif key == ord("r"):
                if last_warped is not None:
                    ref_path.parent.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(ref_path), last_warped)
                    print(f"[SAVED] Empty-lot reference image -> {ref_path}")
                else:
                    print("[WARN] Cannot capture reference: 4 ArUco markers not visible.")
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
