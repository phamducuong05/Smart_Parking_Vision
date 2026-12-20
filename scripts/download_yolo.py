"""Download official Ultralytics YOLO11n weights into `models/yolo11n.pt`."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "models"
TARGET_WEIGHT = MODELS_DIR / "yolo11n.pt"


def main() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if TARGET_WEIGHT.exists() and TARGET_WEIGHT.stat().st_size > 1_000_000:
        print(f"[OK] Weight already present: {TARGET_WEIGHT} ({TARGET_WEIGHT.stat().st_size / 1e6:.2f} MB)")
        return

    try:
        from ultralytics import YOLO
    except ImportError:
        print("ERROR: `ultralytics` is not installed. Run: pip install ultralytics")
        sys.exit(1)

    print("Downloading official YOLO11n weights...")
    # Ultralytics downloads yolo11n.pt automatically when given its model filename/path
    model = YOLO(str(TARGET_WEIGHT))
    if not TARGET_WEIGHT.exists():
        # Fallback if downloaded into current working directory
        cwd_file = Path("yolo11n.pt")
        if cwd_file.exists():
            shutil.move(str(cwd_file), str(TARGET_WEIGHT))

    if TARGET_WEIGHT.exists():
        size_mb = TARGET_WEIGHT.stat().st_size / (1024 * 1024)
        print(f"[OK] Saved YOLO11n weights -> {TARGET_WEIGHT} ({size_mb:.2f} MB)")
        print(f"[OK] Classes loaded: {len(model.names)}")
    else:
        print("ERROR: Download did not produce models/yolo11n.pt")
        sys.exit(1)


if __name__ == "__main__":
    main()
