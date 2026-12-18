"""
Smart Parking Vision - Main Application Entry Point

Starts:
  1. Threaded phone camera capture (OpenCV)
  2. ArUco top-down warp + Phase 1/Phase 2 slot detector + ~1s debounce
  3. MQTT publisher to broker.hivemq.com (<prefix>/slots, <prefix>/alerts)
  4. Flask web dashboard (Vietnamese UI + MJPEG video stream)

Usage:
    python src/main.py
    python src/main.py --camera 1
    python src/main.py --camera http://192.168.1.5:4747/video --port 5000
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pipeline import ParkingPipeline
from src.vision.camera import parse_camera_source
from src.web.app import create_app


def main():
    parser = argparse.ArgumentParser(description="Smart Parking Vision IoT Server")
    parser.add_argument(
        "--camera",
        default=None,
        help="Override camera index (e.g. 0, 1) or stream URL (e.g. http://ip:4747/video)",
    )
    parser.add_argument("--host", default=None, help="Flask bind host (default from config.json)")
    parser.add_argument("--port", type=int, default=None, help="Flask port (default from config.json)")
    parser.add_argument("--no-mqtt", action="store_true", help="Disable MQTT publishing (offline testing)")
    args = parser.parse_args()

    cam_override = parse_camera_source(args.camera) if args.camera is not None else None
    pipeline = ParkingPipeline(enable_mqtt=not args.no_mqtt, camera_source_override=cam_override)
    pipeline.start()

    app = create_app(pipeline)
    host = args.host or pipeline.cfg["web"].get("host", "0.0.0.0")
    port = args.port or int(pipeline.cfg["web"].get("port", 5000))

    print("==========================================================")
    print(" Smart Parking Vision Server is running!")
    print(f" Dashboard URL : http://127.0.0.1:{port}")
    print(f" Camera source : {pipeline.cfg['camera']['source']!r}")
    print(f" MQTT prefix   : {pipeline.cfg['mqtt']['prefix']}")
    print(" Press Ctrl+C to stop.")
    print("==========================================================")

    try:
        app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
    finally:
        pipeline.stop()


if __name__ == "__main__":
    main()
