"""Main multi-threaded parking vision pipeline decoupling smooth video from detection."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

import cv2
import numpy as np

from .config import DEFAULT_CONFIG_PATH, load_config, resolve_project_path, save_config
from .mqtt_client import ParkingMqttClient
from .vision.camera import CameraStream
from .vision.detector_base import BaseDetector, DetectionResult
from .vision.ref_detector import ReferenceDetector
from .vision.session_store import ParkingSessionStore
from .vision.state_manager import ParkingStateManager
from .vision.warp import ArucoWarper, WarpResult
from .vision.yolo_detector import YoloDetector


def build_detector(cfg: dict[str, Any]) -> BaseDetector:
    det_cfg = cfg["detector"]
    det_type = str(det_cfg.get("type", "reference")).strip().lower()
    if det_type == "yolo":
        model_path = resolve_project_path(det_cfg.get("yolo_model", "models/yolo11n.pt"))
        return YoloDetector(
            model_path=model_path,
            confidence=float(det_cfg.get("yolo_confidence", 0.25)),
            allowed_classes=det_cfg.get("yolo_classes", ["car", "truck", "bus"]),
        )
    ref_path = resolve_project_path(det_cfg.get("reference_image", "data/reference.jpg"))
    return ReferenceDetector(
        reference_path=ref_path,
        diff_threshold=int(det_cfg.get("diff_threshold", 30)),
        occupied_ratio=float(det_cfg.get("occupied_ratio", 0.14)),
        straddle_ratio=float(det_cfg.get("straddle_ratio", 0.20)),
    )


class ParkingPipeline:
    """Orchestrates camera capture, ArUco warp, slot detection, state debounce, and MQTT."""

    def __init__(
        self,
        config_path=DEFAULT_CONFIG_PATH,
        enable_mqtt: bool = True,
        camera_source_override: Optional[int | str] = None,
        database_url_override: Optional[str] = None,
        detector_type_override: Optional[str] = None,
    ) -> None:
        self.config_path = config_path
        self.cfg = load_config(config_path)
        if camera_source_override is not None:
            self.cfg["camera"]["source"] = camera_source_override
        if detector_type_override is not None:
            self.cfg["detector"]["type"] = detector_type_override.strip().lower()

        cam_cfg = self.cfg["camera"]
        self.camera = CameraStream(
            source=cam_cfg["source"],
            width=cam_cfg["width"],
            height=cam_cfg["height"],
            reconnect_interval=cam_cfg.get("reconnect_interval", 2.0),
        )

        warp_cfg = self.cfg["warp"]
        self.warper = ArucoWarper(
            warp_width=warp_cfg["width"],
            warp_height=warp_cfg["height"],
        )

        self.detector: BaseDetector = build_detector(self.cfg)

        storage_cfg = self.cfg.get("storage", {})
        self.session_store = ParkingSessionStore(
            database_url=database_url_override,
            id_prefix=storage_cfg.get("id_prefix", "XE"),
        )
        self.state_manager = ParkingStateManager(
            num_slots=len(self.cfg["slots"]),
            debounce_seconds=float(self.cfg["detector"].get("debounce_seconds", 1.0)),
            session_store=self.session_store,
            camera_lost_policy=storage_cfg.get("camera_lost_policy", "pause_and_timeout"),
            camera_lost_timeout_seconds=float(storage_cfg.get("camera_lost_timeout_seconds", 30.0)),
        )
        self._heartbeat_seconds = max(1.0, float(storage_cfg.get("heartbeat_seconds", 5.0)))
        self._last_heartbeat: float = 0.0
        self._stopped: bool = False

        self.enable_mqtt = enable_mqtt
        mqtt_cfg = self.cfg["mqtt"]
        self.mqtt = ParkingMqttClient(
            broker=mqtt_cfg["broker"],
            port=mqtt_cfg["port"],
            prefix=mqtt_cfg["prefix"],
        )

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._detect_thread: Optional[threading.Thread] = None

        self._latest_warp: WarpResult = WarpResult()
        self._latest_detection: DetectionResult = DetectionResult(
            occupied=[False] * 4,
            scores=[0.0] * 4,
            ready=False,
            status_note="Đang khởi động...",
        )
        self._last_warped_frame: Optional[np.ndarray] = None
        self._detect_fps: float = 0.0

    def start(self) -> "ParkingPipeline":
        self.camera.start()
        if self.enable_mqtt:
            # Publish initial state once on startup
            self.mqtt.start(initial_slots=self.state_manager.slots_payload())

        self._stop_event.clear()
        self._detect_thread = threading.Thread(
            target=self._detection_loop,
            name="DetectionWorker",
            daemon=True,
        )
        self._detect_thread.start()
        return self

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._stop_event.set()
        if self._detect_thread is not None:
            self._detect_thread.join(timeout=3.0)
            self._detect_thread = None
        self.camera.stop()

        # Freeze and finalize every active vehicle timer immediately on system shutdown
        try:
            closed = self.session_store.close_all_active(
                reason="system_shutdown",
                note="Hệ thống tắt — tự dừng tính giờ",
            )
            if closed:
                ids = ", ".join(s["id"] for s in closed)
                print(f"[SHUTDOWN] Đã dừng tính giờ và lưu {len(closed)} lượt xe đang đỗ: {ids}")
        except Exception as exc:
            print(f"[SHUTDOWN] Lỗi khi chốt các lượt xe đang đỗ: {exc}")
        finally:
            self.session_store.dispose()

        if self.enable_mqtt:
            self.mqtt.stop()

    def _detection_loop(self) -> None:
        while not self._stop_event.is_set():
            loop_start = time.monotonic()
            target_fps = max(1.0, float(self.cfg["detector"].get("detect_fps", 5.0)))
            frame, _, connected = self.camera.get_frame()

            if not connected or frame is None:
                with self._lock:
                    self._latest_warp = WarpResult()
                    update = self.state_manager.update(
                        camera_connected=False,
                        all_markers_found=False,
                        missing_markers=[0, 1, 2, 3],
                    )
                self._emit_mqtt(update)
            else:
                warp_res = self.warper.detect_and_warp(frame)
                with self._lock:
                    slot_rects = [list(r) for r in self.cfg["slots"]]

                if warp_res.all_found and warp_res.warped is not None:
                    with self._lock:
                        detector = self.detector
                    det_res = detector.detect(warp_res.warped, slot_rects)
                    with self._lock:
                        self._latest_warp = warp_res
                        self._last_warped_frame = warp_res.warped.copy()
                        self._latest_detection = det_res
                        update = self.state_manager.update(
                            camera_connected=True,
                            all_markers_found=True,
                            missing_markers=[],
                            raw_occupied=det_res.occupied,
                            straddling_pairs=det_res.straddling_pairs,
                            detector_ready=det_res.ready,
                        )
                else:
                    with self._lock:
                        self._latest_warp = warp_res
                        update = self.state_manager.update(
                            camera_connected=True,
                            all_markers_found=False,
                            missing_markers=warp_res.missing_ids,
                        )

                self._emit_mqtt(update)

            if (time.monotonic() - self._last_heartbeat) >= self._heartbeat_seconds:
                self._last_heartbeat = time.monotonic()
                try:
                    self.session_store.heartbeat_active()
                except Exception as exc:
                    print(f"[DB] Heartbeat error: {exc}")

            elapsed = time.monotonic() - loop_start
            sleep_time = max(0.01, (1.0 / target_fps) - elapsed)
            if elapsed > 0:
                inst = 1.0 / max(elapsed, 1.0 / target_fps)
                with self._lock:
                    self._detect_fps = inst if self._detect_fps == 0 else (0.8 * self._detect_fps + 0.2 * inst)
            time.sleep(sleep_time)

    def _emit_mqtt(self, update) -> None:
        if not self.enable_mqtt:
            return
        if update.slots_changed:
            self.mqtt.publish_slots(update.slots_payload)
        for alert in update.new_alerts:
            self.mqtt.publish_alert(alert)

    def switch_detector(self, detector_type: str) -> tuple[bool, str]:
        """Hot-swap detector between 'reference' and 'yolo' without restarting the server."""
        target = str(detector_type).strip().lower()
        if target not in ("reference", "yolo"):
            return False, "Chế độ nhận diện không hợp lệ (chọn 'reference' hoặc 'yolo')."

        with self._lock:
            self.cfg["detector"]["type"] = target
            new_detector = build_detector(self.cfg)
            self.detector = new_detector
            save_config(self.cfg, self.config_path)

        if isinstance(new_detector, YoloDetector) and not new_detector.is_ready:
            return False, f"Đã chuyển sang YOLO11n nhưng chưa tải được model ({self.cfg['detector']['yolo_model']})."

        label = "YOLO11n" if target == "yolo" else "So sánh ảnh mẫu"
        return True, f"Đã chuyển bộ nhận diện sang: {label}"

    def capture_reference(self) -> tuple[bool, str]:
        """Capture current warped frame as the empty-lot reference image."""
        if not isinstance(self.detector, ReferenceDetector):
            return False, "Đang dùng chế độ YOLO11n — không cần chụp ảnh mẫu bãi trống."

        frame, _, connected = self.camera.get_frame()
        if not connected or frame is None:
            return False, "Không đọc được khung hình từ camera."

        warp_res = self.warper.detect_and_warp(frame)
        if not warp_res.all_found or warp_res.warped is None:
            missing = ", ".join(str(m) for m in warp_res.missing_ids)
            return False, f"Chưa nhìn thấy đủ 4 mã ArUco (thiếu ID: {missing})."

        with self._lock:
            ok = self.detector.capture_reference(warp_res.warped)
        if ok:
            return True, "Đã lưu ảnh mẫu bãi đỗ trống thành công!"
        return False, "Không thể ghi file ảnh mẫu."

    def update_detector_params(
        self,
        diff_threshold: Optional[int] = None,
        occupied_ratio: Optional[float] = None,
        straddle_ratio: Optional[float] = None,
        debounce_seconds: Optional[float] = None,
        yolo_confidence: Optional[float] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if isinstance(self.detector, ReferenceDetector):
                self.detector.update_params(
                    diff_threshold=diff_threshold,
                    occupied_ratio=occupied_ratio,
                    straddle_ratio=straddle_ratio,
                )
                self.cfg["detector"]["diff_threshold"] = self.detector.diff_threshold
                self.cfg["detector"]["occupied_ratio"] = self.detector.occupied_ratio
                self.cfg["detector"]["straddle_ratio"] = self.detector.straddle_ratio
            elif isinstance(self.detector, YoloDetector) and yolo_confidence is not None:
                self.detector.update_params(confidence=yolo_confidence)
                self.cfg["detector"]["yolo_confidence"] = self.detector.confidence

            if yolo_confidence is not None:
                self.cfg["detector"]["yolo_confidence"] = max(0.05, min(0.95, float(yolo_confidence)))

            if debounce_seconds is not None:
                self.state_manager.set_debounce(debounce_seconds)
                self.cfg["detector"]["debounce_seconds"] = self.state_manager.debounce_seconds

            save_config(self.cfg, self.config_path)
            return dict(self.cfg["detector"])

    def update_slot_rects(self, slots: list[list[int]]) -> tuple[bool, str]:
        if len(slots) != 4:
            return False, "Cần đúng 4 hình chữ nhật cho 4 ô đỗ."
        clean: list[list[int]] = []
        w_max = int(self.cfg["warp"]["width"])
        h_max = int(self.cfg["warp"]["height"])
        for rect in slots:
            if len(rect) != 4:
                return False, "Mỗi ô đỗ cần đúng 4 giá trị [x, y, w, h]."
            x, y, w, h = [int(v) for v in rect]
            x = max(0, min(w_max - 10, x))
            y = max(0, min(h_max - 10, y))
            w = max(10, min(w_max - x, w))
            h = max(10, min(h_max - y, h))
            clean.append([x, y, w, h])

        with self._lock:
            self.cfg["slots"] = clean
            save_config(self.cfg, self.config_path)
        return True, "Đã cập nhật tọa độ 4 ô đỗ."

    def get_annotated_frame(self, view: str = "warped") -> np.ndarray:
        """
        Render a smooth annotated BGR frame for MJPEG streaming.
        - view='warped': top-down warped lot with green/red slot overlays (falls back to raw with banner if markers missing)
        - view='raw': raw camera view with detected ArUco markers and bounding quad
        """
        frame, cam_fps, connected = self.camera.get_frame()
        w_out = int(self.cfg["warp"]["width"])
        h_out = int(self.cfg["warp"]["height"])

        if not connected or frame is None:
            canvas = np.zeros((h_out, w_out, 3), dtype=np.uint8)
            canvas[:] = (28, 28, 34)
            cv2.putText(
                canvas,
                "MAT TIN HIEU CAMERA",
                (w_out // 2 - 210, h_out // 2 - 15),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.1,
                (60, 80, 255),
                3,
                cv2.LINE_AA,
            )
            cv2.putText(
                canvas,
                "Dang thu ket noi lai camera dien thoai...",
                (w_out // 2 - 230, h_out // 2 + 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (200, 200, 210),
                2,
                cv2.LINE_AA,
            )
            return canvas

        with self._lock:
            warp_res = self._latest_warp
            det_res = self._latest_detection
            confirmed_occ = list(self.state_manager.confirmed_occupied)
            slot_rects = [list(r) for r in self.cfg["slots"]]
            det_fps = self._detect_fps

        if view == "raw":
            vis = self.warper.draw_markers(frame, warp_res)
            status_txt = (
                f"ArUco: 4/4 OK | Cam: {cam_fps:.1f} FPS | Detect: {det_fps:.1f} FPS"
                if warp_res.all_found
                else f"THIEU ARUCO ID: {warp_res.missing_ids} | Cam: {cam_fps:.1f} FPS"
            )
            bar_color = (30, 130, 40) if warp_res.all_found else (0, 120, 230)
            cv2.rectangle(vis, (0, 0), (vis.shape[1], 42), bar_color, -1)
            cv2.putText(vis, status_txt, (14, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255), 2, cv2.LINE_AA)
            return vis

        # view == "warped": compute live warp smoothly using latest homography / live frame
        if warp_res.all_found and len(warp_res.centers) == 4:
            src_pts = np.array([warp_res.centers[mid] for mid in (0, 1, 2, 3)], dtype=np.float32)
            dst_pts = np.array(
                [[0, 0], [w_out - 1, 0], [w_out - 1, h_out - 1], [0, h_out - 1]],
                dtype=np.float32,
            )
            matrix = cv2.getPerspectiveTransform(src_pts, dst_pts)
            vis = cv2.warpPerspective(frame, matrix, (w_out, h_out))
            active_by_slot = self.session_store.get_active_by_slot()
            vis = self._draw_slot_overlays(
                vis, slot_rects, confirmed_occ, det_res, cam_fps, det_fps, active_by_slot
            )
            return vis

        # Markers missing: show raw camera resized to output frame with clear warning banner
        vis = self.warper.draw_markers(frame, warp_res)
        vis = cv2.resize(vis, (w_out, h_out))
        cv2.rectangle(vis, (0, 0), (w_out, 50), (0, 95, 220), -1)
        missing_str = ",".join(str(m) for m in warp_res.missing_ids)
        cv2.putText(
            vis,
            f"KHONG THAY DU 4 MA ARUCO (Thieu ID: {missing_str}) - Giu trang thai cu",
            (12, 33),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        return vis

    @staticmethod
    def _draw_slot_overlays(
        vis: np.ndarray,
        slot_rects: list[list[int]],
        confirmed_occ: list[bool],
        det_res: DetectionResult,
        cam_fps: float,
        det_fps: float,
        active_by_slot: Optional[dict[str, dict[str, Any]]] = None,
    ) -> np.ndarray:
        overlay = vis.copy()

        straddle_slots = {s for pair in det_res.straddling_pairs for s in pair}

        for i, rect in enumerate(slot_rects):
            x, y, w, h = [int(v) for v in rect]
            is_occ = confirmed_occ[i] if i < len(confirmed_occ) else False
            score = det_res.scores[i] if i < len(det_res.scores) else 0.0

            # Green = free, Red = occupied (BGR)
            color = (45, 55, 235) if is_occ else (50, 205, 70)
            if (i + 1) in straddle_slots:
                color = (0, 165, 255)  # Orange highlight if straddling

            cv2.rectangle(overlay, (x, y), (x + w, y + h), color, -1)
            cv2.rectangle(vis, (x, y), (x + w, y + h), color, 3)

            label = f"O {i + 1}: {'CO XE' if is_occ else 'TRONG'}"
            cv2.rectangle(vis, (x, max(0, y - 28)), (x + w, y), color, -1)
            cv2.putText(
                vis,
                label,
                (x + 6, max(18, y - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
            cv2.putText(
                vis,
                f"{score * 100:.1f}%",
                (x + 8, y + h - 10),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
            active_sess = (active_by_slot or {}).get(str(i + 1))
            if is_occ and active_sess is not None:
                sec = int(active_sess.get("duration_seconds", 0))
                mins, rem_s = divmod(sec, 60)
                badge_txt = f"{active_sess['id']} {mins:02d}:{rem_s:02d}"
                cv2.putText(
                    vis,
                    badge_txt,
                    (x + 6, y + 22),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.46,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )

        cv2.addWeighted(overlay, 0.22, vis, 0.78, 0, vis)

        # Draw crisp YOLO bounding boxes & confidence pills on top of the slot tint
        for bx1, by1, bx2, by2, conf, cls_label in det_res.boxes:
            box_color = (0, 215, 255)  # Bright amber-yellow (BGR)
            cv2.rectangle(vis, (bx1, by1), (bx2, by2), box_color, 2, cv2.LINE_AA)
            tag = f"{cls_label} {conf * 100:.0f}%"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
            ty = max(th + 8, by1)
            cv2.rectangle(vis, (bx1, ty - th - 7), (bx1 + tw + 10, ty), box_color, -1)
            cv2.putText(
                vis,
                tag,
                (bx1 + 5, ty - 4),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (20, 20, 24),
                1,
                cv2.LINE_AA,
            )

        # Bottom status strip
        h_img, w_img = vis.shape[:2]
        cv2.rectangle(vis, (0, h_img - 32), (w_img, h_img), (20, 22, 28), -1)
        free_n = sum(1 for occ in confirmed_occ if not occ)
        info = f"Trong: {free_n}/4 | Cam: {cam_fps:.1f} FPS | Detect: {det_fps:.1f} FPS"
        if not det_res.ready:
            info = det_res.status_note or "Bo nhan dien chua san sang!"
        cv2.putText(
            vis,
            info,
            (12, h_img - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.56,
            (0, 220, 255) if not det_res.ready else (230, 235, 240),
            2,
            cv2.LINE_AA,
        )
        return vis

    def get_status_snapshot(self) -> dict[str, Any]:
        _, cam_fps, cam_connected = self.camera.get_frame()
        with self._lock:
            has_ref = isinstance(self.detector, ReferenceDetector) and self.detector.has_reference
            det_ready = (
                self.detector.is_ready
                if isinstance(self.detector, YoloDetector)
                else has_ref
            )
            return {
                "slots_payload": self.state_manager.slots_payload(),
                "occupied": list(self.state_manager.confirmed_occupied),
                "free_count": self.state_manager.free_count(),
                "scores": list(self._latest_detection.scores),
                "straddling_pairs": [list(p) for p in self._latest_detection.straddling_pairs],
                "detector": {
                    "type": self.detector.name,
                    "ready": det_ready,
                    "has_reference": has_ref,
                    "status_note": self._latest_detection.status_note,
                    "diff_threshold": self.cfg["detector"]["diff_threshold"],
                    "occupied_ratio": self.cfg["detector"]["occupied_ratio"],
                    "straddle_ratio": self.cfg["detector"]["straddle_ratio"],
                    "debounce_seconds": self.cfg["detector"]["debounce_seconds"],
                    "yolo_model": self.cfg["detector"].get("yolo_model", "models/yolo11n.pt"),
                    "yolo_confidence": self.cfg["detector"].get("yolo_confidence", 0.25),
                },
                "camera": {
                    "connected": cam_connected,
                    "fps": round(cam_fps, 1),
                    "source": self.cfg["camera"]["source"],
                },
                "aruco": {
                    "all_found": self._latest_warp.all_found,
                    "found_ids": list(self._latest_warp.found_ids),
                    "missing_ids": list(self._latest_warp.missing_ids),
                },
                "mqtt": {
                    "connected": self.mqtt.is_connected,
                    "esp32_status": self.mqtt.esp32_status,
                    "broker": self.cfg["mqtt"]["broker"],
                    "ws_url": self.cfg["mqtt"]["ws_url"],
                    "prefix": self.cfg["mqtt"]["prefix"],
                },
                "slots_rects": [list(r) for r in self.cfg["slots"]],
                "warp_size": [self.cfg["warp"]["width"], self.cfg["warp"]["height"]],
                "active_alerts": list(self.state_manager.active_alerts.values()),
                "alert_history": list(self.state_manager.alert_history),
                "event_log": list(self.state_manager.event_log),
                "active_sessions": self.session_store.get_active_by_slot(),
                "sessions": self.session_store.list_sessions(limit=100),
                "session_summary": self.session_store.get_summary(),
                "database": {
                    "backend": self.session_store.backend_label,
                    "is_fallback": self.session_store.is_fallback,
                    "camera_lost_policy": self.state_manager.camera_lost_policy,
                    "camera_lost_timeout_seconds": self.state_manager.camera_lost_timeout_seconds,
                },
            }
