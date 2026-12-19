"""Unit tests for ArUco warp, Phase 1/Phase 2 detectors, state debouncing, alerts, and Flask API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pipeline import ParkingPipeline
from src.vision.ref_detector import ReferenceDetector
from src.vision.session_store import ParkingSessionStore, format_duration_vi
from src.vision.state_manager import ParkingStateManager
from src.vision.warp import ArucoWarper
from src.vision.yolo_detector import YoloDetector
from src.web.app import create_app


DEFAULT_SLOTS = [
    [55, 70, 155, 260],
    [230, 70, 155, 260],
    [415, 70, 155, 260],
    [590, 70, 155, 260],
]


class TestArucoWarper(unittest.TestCase):
    def _build_scene_with_markers(self, include_ids=(0, 1, 2, 3)) -> np.ndarray:
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        scene = np.full((720, 1280, 3), 35, dtype=np.uint8)
        positions = {
            0: (140, 100),
            1: (1020, 120),
            2: (1060, 560),
            3: (100, 540),
        }
        for mid in include_ids:
            cx, cy = positions[mid]
            marker = cv2.aruco.generateImageMarker(dictionary, mid, 90)
            card = cv2.copyMakeBorder(marker, 18, 18, 18, 18, cv2.BORDER_CONSTANT, value=255)
            card_bgr = cv2.cvtColor(card, cv2.COLOR_GRAY2BGR)
            h, w = card_bgr.shape[:2]
            scene[cy - h // 2 : cy - h // 2 + h, cx - w // 2 : cx - w // 2 + w] = card_bgr
        return scene

    def test_detects_all_four_markers_and_warps(self):
        warper = ArucoWarper(800, 400)
        result = warper.detect_and_warp(self._build_scene_with_markers((0, 1, 2, 3)))
        self.assertTrue(result.all_found)
        self.assertEqual(result.missing_ids, [])
        self.assertIsNotNone(result.warped)
        self.assertEqual(result.warped.shape, (400, 800, 3))

    def test_reports_missing_marker(self):
        warper = ArucoWarper(800, 400)
        result = warper.detect_and_warp(self._build_scene_with_markers((0, 1, 3)))
        self.assertFalse(result.all_found)
        self.assertEqual(result.missing_ids, [2])
        self.assertIsNone(result.warped)


class TestDetectors(unittest.TestCase):
    def test_reference_detector_empty_occupied_and_straddling(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            det = ReferenceDetector(
                reference_path=Path(tmpdir) / "reference.jpg",
                diff_threshold=30,
                occupied_ratio=0.14,
                straddle_ratio=0.20,
            )
            self.assertFalse(det.has_reference)

            empty_lot = np.full((400, 800, 3), 35, dtype=np.uint8)
            not_ready = det.detect(empty_lot, DEFAULT_SLOTS)
            self.assertFalse(not_ready.ready)

            self.assertTrue(det.capture_reference(empty_lot))
            res_empty = det.detect(empty_lot, DEFAULT_SLOTS)
            self.assertTrue(res_empty.ready)
            self.assertEqual(res_empty.occupied, [False, False, False, False])
            self.assertEqual(res_empty.straddling_pairs, [])

            # Place cars neatly inside Slot 1 and Slot 3
            cars = empty_lot.copy()
            cv2.rectangle(cars, (85, 110), (185, 290), (20, 60, 220), -1)
            cv2.rectangle(cars, (445, 110), (545, 290), (230, 210, 40), -1)
            res_cars = det.detect(cars, DEFAULT_SLOTS)
            self.assertEqual(res_cars.occupied, [True, False, True, False])
            self.assertEqual(res_cars.straddling_pairs, [])

            # Place a car straddling the boundary between Slot 2 and Slot 3
            straddle = empty_lot.copy()
            cv2.rectangle(straddle, (320, 120), (490, 280), (220, 220, 220), -1)
            res_straddle = det.detect(straddle, DEFAULT_SLOTS)
            self.assertIn((2, 3), res_straddle.straddling_pairs)

    def test_yolo_detector_handles_missing_weights_gracefully(self):
        det = YoloDetector(model_path="models/non_existent_weights.pt")
        frame = np.zeros((400, 800, 3), dtype=np.uint8)
        res = det.detect(frame, DEFAULT_SLOTS)
        self.assertFalse(res.ready)
        self.assertEqual(len(res.occupied), 4)


class TestParkingStateManager(unittest.TestCase):
    def test_debounce_keeps_state_until_1s_elapsed(self):
        sm = ParkingStateManager(num_slots=4, debounce_seconds=1.0)
        self.assertEqual(sm.slots_payload(), "1111")

        u1 = sm.update(True, True, [], [True, False, True, False], [], True, now=10.0)
        self.assertFalse(u1.slots_changed)
        self.assertEqual(u1.slots_payload, "1111")

        u2 = sm.update(True, True, [], [True, False, True, False], [], True, now=10.7)
        self.assertFalse(u2.slots_changed)

        u3 = sm.update(True, True, [], [True, False, True, False], [], True, now=11.05)
        self.assertTrue(u3.slots_changed)
        self.assertEqual(u3.slots_payload, "0101")
        self.assertEqual(len(u3.new_events), 2)

    def test_missing_markers_and_camera_lost_preserve_last_state(self):
        sm = ParkingStateManager(num_slots=4, debounce_seconds=1.0)
        sm.update(True, True, [], [True, False, False, False], [], True, now=1.0)
        sm.update(True, True, [], [True, False, False, False], [], True, now=2.1)
        self.assertEqual(sm.slots_payload(), "0111")

        # Markers disappear -> keep "0111" and emit markers_missing
        sm.update(True, False, [1, 2], None, None, True, now=3.0)
        u_miss = sm.update(True, False, [1, 2], None, None, True, now=3.7)
        self.assertEqual(u_miss.slots_payload, "0111")
        self.assertFalse(u_miss.slots_changed)
        self.assertTrue(any(a["type"] == "markers_missing" for a in u_miss.new_alerts))

        # Camera disconnects -> keep "0111" and emit camera_lost
        u_cam = sm.update(False, False, [0, 1, 2, 3], None, None, True, now=4.5)
        self.assertEqual(u_cam.slots_payload, "0111")
        self.assertTrue(any(a["type"] == "camera_lost" for a in u_cam.new_alerts))

    def test_lot_full_and_straddling_alerts(self):
        sm = ParkingStateManager(num_slots=4, debounce_seconds=1.0)
        sm.update(True, True, [], [True, True, True, True], [(2, 3)], True, now=5.0)
        u_full = sm.update(True, True, [], [True, True, True, True], [(2, 3)], True, now=6.1)
        self.assertEqual(u_full.slots_payload, "0000")
        alert_types = {a["type"] for a in u_full.new_alerts}
        self.assertIn("lot_full", alert_types)
        self.assertIn("car_straddling", alert_types)


class TestParkingSessionStore(unittest.TestCase):
    def test_session_lifecycle_persistence_and_csv_export(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = Path(tmpdir) / "sessions.json"
            store = ParkingSessionStore(store_path, id_prefix="XE")

            t0 = datetime(2026, 12, 19, 15, 0, 0, tzinfo=timezone(timedelta(hours=7)))
            s1 = store.start_session(slot=1, arrived_at=t0)
            self.assertEqual(s1["id"], "XE-0001")
            self.assertEqual(s1["status"], "parked")
            self.assertEqual(s1["slot"], 1)

            # Live elapsed check while parked
            active = store.get_active_by_slot(now=t0 + timedelta(seconds=75))
            self.assertIn("1", active)
            self.assertEqual(active["1"]["duration_seconds"], 75)
            self.assertEqual(active["1"]["duration_text"], "1 phút 15 giây")

            # Departure finishes session and persists duration
            ended = store.end_session(slot=1, left_at=t0 + timedelta(seconds=125))
            self.assertIsNotNone(ended)
            self.assertEqual(ended["id"], "XE-0001")
            self.assertEqual(ended["status"], "completed")
            self.assertEqual(ended["duration_seconds"], 125)
            self.assertEqual(ended["duration_text"], "2 phút 05 giây")

            # Reloading from disk preserves ID sequence & history
            reloaded = ParkingSessionStore(store_path, id_prefix="XE")
            s2 = reloaded.start_session(slot=3, arrived_at=t0 + timedelta(minutes=5))
            self.assertEqual(s2["id"], "XE-0002")
            self.assertEqual(len(reloaded.list_sessions()), 2)

            csv_text = reloaded.export_csv()
            self.assertIn("XE-0001", csv_text)
            self.assertIn("XE-0002", csv_text)
            self.assertIn("2 phút 05 giây", csv_text)

    def test_state_manager_records_sessions_on_arrive_and_leave(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ParkingSessionStore(Path(tmpdir) / "sessions.json")
            sm = ParkingStateManager(num_slots=4, debounce_seconds=1.0, session_store=store)

            # Arrive in Slot 2
            sm.update(True, True, [], [False, True, False, False], [], True, now=1.0)
            u_in = sm.update(True, True, [], [False, True, False, False], [], True, now=2.1)
            self.assertTrue(u_in.slots_changed)
            self.assertEqual(u_in.new_events[0]["id"], "XE-0001")
            self.assertIn("2", store.get_active_by_slot())

            # Leave Slot 2
            sm.update(True, True, [], [False, False, False, False], [], True, now=5.0)
            u_out = sm.update(True, True, [], [False, False, False, False], [], True, now=6.2)
            self.assertTrue(u_out.slots_changed)
            self.assertEqual(u_out.new_events[0]["id"], "XE-0001")
            self.assertEqual(store.get_active_by_slot(), {})
            self.assertEqual(store.list_sessions()[0]["status"], "completed")

    def test_format_duration_vi(self):
        self.assertEqual(format_duration_vi(9), "9 giây")
        self.assertEqual(format_duration_vi(65), "1 phút 05 giây")
        self.assertEqual(format_duration_vi(3662), "1 giờ 01 phút 02 giây")


class TestFlaskDashboard(unittest.TestCase):
    def test_routes_and_vietnamese_ui(self):
        pipeline = ParkingPipeline(enable_mqtt=False)
        app = create_app(pipeline)
        client = app.test_client()

        resp = client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Bãi Đỗ Xe Thông Minh", html)
        self.assertIn("Cảnh báo thời gian thực", html)
        self.assertIn("Nhật ký xe vào / ra", html)
        self.assertIn("Quản lý lượt đỗ xe theo ID", html)

        status_resp = client.get("/api/status")
        self.assertEqual(status_resp.status_code, 200)
        data = status_resp.get_json()
        self.assertEqual(data["slots_payload"], "1111")
        self.assertEqual(data["free_count"], 4)
        self.assertIn("sessions", data)
        self.assertIn("session_summary", data)

        sess_resp = client.get("/api/sessions")
        self.assertEqual(sess_resp.status_code, 200)
        self.assertIn("sessions", sess_resp.get_json())

        csv_resp = client.get("/api/sessions/export")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp.content_type)


if __name__ == "__main__":
    unittest.main()
