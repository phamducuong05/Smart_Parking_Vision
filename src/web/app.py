"""Flask web server providing MJPEG video stream, configuration APIs, and Vietnamese UI."""

from __future__ import annotations

import time
from typing import Generator

import cv2
from flask import Flask, Response, jsonify, render_template, request

from ..pipeline import ParkingPipeline


def create_app(pipeline: ParkingPipeline) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    jpeg_quality = int(pipeline.cfg["web"].get("jpeg_quality", 80))

    def generate_mjpeg(view: str) -> Generator[bytes, None, None]:
        encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality]
        while True:
            frame = pipeline.get_annotated_frame(view=view)
            ok, buffer = cv2.imencode(".jpg", frame, encode_params)
            if ok:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + buffer.tobytes()
                    + b"\r\n"
                )
            time.sleep(0.04)  # ~25 FPS smooth MJPEG stream independent of detection rate

    @app.route("/")
    def index():
        snapshot = pipeline.get_status_snapshot()
        return render_template("index.html", initial=snapshot)

    @app.route("/video_feed")
    def video_feed():
        view = request.args.get("view", "warped")
        if view not in ("warped", "raw"):
            view = "warped"
        return Response(
            generate_mjpeg(view),
            mimetype="multipart/x-mixed-replace; boundary=frame",
        )

    @app.route("/api/status")
    def api_status():
        return jsonify(pipeline.get_status_snapshot())

    @app.route("/api/capture_reference", methods=["POST"])
    def api_capture_reference():
        ok, message = pipeline.capture_reference()
        return jsonify({"ok": ok, "message": message}), (200 if ok else 400)

    @app.route("/api/detector", methods=["POST"])
    def api_switch_detector():
        data = request.get_json(silent=True) or {}
        det_type = data.get("type", "")
        ok, message = pipeline.switch_detector(det_type)
        return jsonify({
            "ok": ok,
            "type": pipeline.detector.name,
            "message": message,
        }), (200 if ok else 400)

    @app.route("/api/config", methods=["POST"])
    def api_update_config():
        data = request.get_json(silent=True) or {}
        updated = pipeline.update_detector_params(
            diff_threshold=data.get("diff_threshold"),
            occupied_ratio=data.get("occupied_ratio"),
            straddle_ratio=data.get("straddle_ratio"),
            debounce_seconds=data.get("debounce_seconds"),
            yolo_confidence=data.get("yolo_confidence"),
        )
        return jsonify({"ok": True, "detector": updated, "message": "Đã lưu thông số nhận diện!"})

    @app.route("/api/slots", methods=["POST"])
    def api_update_slots():
        data = request.get_json(silent=True) or {}
        slots = data.get("slots")
        if not isinstance(slots, list):
            return jsonify({"ok": False, "message": "Dữ liệu tọa độ ô không hợp lệ."}), 400
        ok, message = pipeline.update_slot_rects(slots)
        return jsonify({"ok": ok, "message": message}), (200 if ok else 400)

    @app.route("/api/sessions")
    def api_sessions():
        return jsonify({
            "sessions": pipeline.session_store.list_sessions(limit=200),
            "active_by_slot": pipeline.session_store.get_active_by_slot(),
            "summary": pipeline.session_store.get_summary(),
        })

    @app.route("/api/sessions/export")
    def api_sessions_export():
        csv_text = pipeline.session_store.export_csv()
        return Response(
            csv_text,
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=lich_su_do_xe.csv"},
        )

    @app.route("/api/sessions/clear", methods=["POST"])
    def api_sessions_clear():
        removed = pipeline.session_store.clear_completed()
        return jsonify({
            "ok": True,
            "removed": removed,
            "message": f"Đã xóa {removed} lượt đỗ đã hoàn tất.",
        })

    return app
