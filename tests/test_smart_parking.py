"""Unit tests for ArUco warp, detectors, DB sessions, shutdown/camera-lost lifecycle, Alembic, and Flask."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config import Settings
from src.pipeline import ParkingPipeline
from src.vision.ref_detector import ReferenceDetector
from src.vision.session_store import ParkingSessionStore, format_duration_vi
from src.vision.state_manager import ParkingStateManager
from src.vision.warp import ArucoWarper
from src.vision.yolo_detector import YoloDetector
from src.web.app import create_app


DEFAULT_SLOTS = [
    [200, 88, 108, 242],
    [316, 88, 106, 242],
    [430, 88, 104, 242],
    [542, 88, 102, 242],
]


class TestDatabaseSettingsAndMigrations(unittest.TestCase):
    def test_neon_url_rewritten_to_psycopg_driver(self):
        s = Settings(
            _env_file=None,
            database_url="postgresql://user:pass@ep-demo.ap-southeast-1.aws.neon.tech/neondb?sslmode=require",
        )
        self.assertTrue(s.database_url.startswith("postgresql+psycopg://"))
        self.assertEqual(s.db_backend_label, "PostgreSQL (Neon Cloud)")

    def test_default_url_points_to_local_docker_postgres(self):
        s = Settings(_env_file=None, database_url="")
        self.assertEqual(
            s.database_url,
            "postgresql+psycopg://parking:parking@localhost:5432/smart_parking",
        )

    def test_alembic_upgrade_and_downgrade(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "alembic_test.db"
            env = dict(os.environ)
            env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"

            up = subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(up.returncode, 0, msg=f"alembic upgrade failed:\n{up.stderr}")

            down = subprocess.run(
                [sys.executable, "-m", "alembic", "downgrade", "base"],
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(down.returncode, 0, msg=f"alembic downgrade failed:\n{down.stderr}")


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
            cv2.rectangle(cars, (215, 115), (295, 295), (20, 60, 220), -1)
            cv2.rectangle(cars, (445, 115), (520, 295), (230, 210, 40), -1)
            res_cars = det.detect(cars, DEFAULT_SLOTS)
            self.assertEqual(res_cars.occupied, [True, False, True, False])
            self.assertEqual(res_cars.straddling_pairs, [])

            # Place a car straddling the boundary between Slot 2 and Slot 3
            straddle = empty_lot.copy()
            cv2.rectangle(straddle, (370, 130), (485, 275), (220, 220, 220), -1)
            res_straddle = det.detect(straddle, DEFAULT_SLOTS)
            self.assertIn((2, 3), res_straddle.straddling_pairs)

    def test_yolo_detector_handles_missing_weights_gracefully(self):
        det = YoloDetector(model_path="models/non_existent_weights.pt")
        frame = np.zeros((400, 800, 3), dtype=np.uint8)
        res = det.detect(frame, DEFAULT_SLOTS)
        self.assertFalse(res.ready)
        self.assertEqual(len(res.occupied), 4)


class TestParkingSessionStoreAndLifecycle(unittest.TestCase):
    def _sqlite_url(self, tmpdir: str, name: str = "test.db") -> str:
        return f"sqlite:///{(Path(tmpdir) / name).as_posix()}"

    def test_session_lifecycle_pause_resume_and_csv_export(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            url = self._sqlite_url(tmpdir)
            store = ParkingSessionStore(database_url=url, id_prefix="XE", auto_create_tables=True)
            try:
                t0 = datetime(2026, 12, 19, 8, 0, 0, tzinfo=timezone.utc)
                s1 = store.start_session(slot=1, arrived_at=t0)
                self.assertEqual(s1["id"], "XE-0001")
                self.assertEqual(s1["status"], "parked")

                # Pause during camera drop (t0+60s .. t0+80s -> 20s paused gap)
                paused = store.pause_all_active(paused_at=t0 + timedelta(seconds=60))
                self.assertEqual(len(paused), 1)
                self.assertEqual(paused[0]["status"], "paused")
                self.assertEqual(paused[0]["duration_seconds"], 60)

                resumed = store.resume_slot(slot=1, resumed_at=t0 + timedelta(seconds=80))
                self.assertIsNotNone(resumed)
                self.assertEqual(resumed["status"], "parked")
                self.assertEqual(resumed["paused_seconds"], 20)

                # Leave at t0+145s -> net held = 145 - 20 = 125s (2 phut 05 giay)
                ended = store.end_session(slot=1, left_at=t0 + timedelta(seconds=145))
                self.assertIsNotNone(ended)
                self.assertEqual(ended["duration_seconds"], 125)
                self.assertEqual(ended["duration_text"], "2 phút 05 giây")
                self.assertEqual(ended["end_reason"], "normal_departure")

                csv_text = store.export_csv()
                self.assertIn("XE-0001", csv_text)
                self.assertIn("2 phút 05 giây", csv_text)
            finally:
                store.dispose()

    def test_shutdown_freezes_timers_and_crash_recovery_uses_last_seen(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            url = self._sqlite_url(tmpdir)
            t0 = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
            store = ParkingSessionStore(database_url=url, auto_create_tables=True)
            try:
                store.start_session(slot=2, arrived_at=t0)
                store.heartbeat_active(now=t0 + timedelta(seconds=42))
                # Simulate hard crash (dispose without calling close_all_active)
            finally:
                store.dispose()

            # Restarting store recovers orphaned session at exact last_seen_at (42s)
            recovered_store = ParkingSessionStore(database_url=url, auto_create_tables=True)
            try:
                rows = recovered_store.list_sessions()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["status"], "completed")
                self.assertEqual(rows[0]["duration_seconds"], 42)
                self.assertEqual(rows[0]["end_reason"], "crash_recovery")

                # Start another stay and simulate clean system shutdown
                recovered_store.start_session(slot=3, arrived_at=t0 + timedelta(minutes=5))
                closed = recovered_store.close_all_active(
                    reason="system_shutdown",
                    closed_at=t0 + timedelta(minutes=6, seconds=10),
                )
                self.assertEqual(len(closed), 1)
                self.assertEqual(closed[0]["id"], "XE-0002")
                self.assertEqual(closed[0]["duration_seconds"], 70)
                self.assertEqual(closed[0]["end_reason"], "system_shutdown")
            finally:
                recovered_store.dispose()

    def test_camera_lost_pause_and_timeout_policy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ParkingSessionStore(
                database_url=self._sqlite_url(tmpdir),
                auto_create_tables=True,
            )
            try:
                sm = ParkingStateManager(
                    num_slots=4,
                    debounce_seconds=1.0,
                    session_store=store,
                    camera_lost_policy="pause_and_timeout",
                    camera_lost_timeout_seconds=30.0,
                )
                # Car parks in Slot 1
                sm.update(True, True, [], [True, False, False, False], [], True, now=1.0)
                sm.update(True, True, [], [True, False, False, False], [], True, now=2.1)
                self.assertEqual(store.get_active_by_slot()["1"]["status"], "parked")

                # Camera disconnects -> session immediately pauses
                sm.update(False, False, [0, 1, 2, 3], None, None, True, now=10.0)
                self.assertEqual(store.get_active_by_slot()["1"]["status"], "paused")

                # Camera stays disconnected > 30s -> session auto-stops cleanly
                sm.update(False, False, [0, 1, 2, 3], None, None, True, now=41.0)
                self.assertEqual(store.get_active_by_slot(), {})
                latest = store.list_sessions()[0]
                self.assertEqual(latest["status"], "completed")
                self.assertEqual(latest["end_reason"], "camera_lost_timeout")
            finally:
                store.dispose()

    def test_format_duration_vi(self):
        self.assertEqual(format_duration_vi(9), "9 giây")
        self.assertEqual(format_duration_vi(65), "1 phút 05 giây")
        self.assertEqual(format_duration_vi(3662), "1 giờ 01 phút 02 giây")


class TestParkingStateManager(unittest.TestCase):
    def test_debounce_and_alerts(self):
        sm = ParkingStateManager(num_slots=4, debounce_seconds=1.0)
        self.assertEqual(sm.slots_payload(), "1111")

        u1 = sm.update(True, True, [], [True, False, True, False], [], True, now=10.0)
        self.assertFalse(u1.slots_changed)
        u2 = sm.update(True, True, [], [True, False, True, False], [], True, now=11.1)
        self.assertTrue(u2.slots_changed)
        self.assertEqual(u2.slots_payload, "0101")

        # Missing marker keeps last state
        sm.update(True, False, [2], None, None, True, now=12.0)
        u_miss = sm.update(True, False, [2], None, None, True, now=12.7)
        self.assertEqual(u_miss.slots_payload, "0101")
        self.assertTrue(any(a["type"] == "markers_missing" for a in u_miss.new_alerts))

        # Lot full + straddling
        sm.update(True, True, [], [True, True, True, True], [(2, 3)], True, now=14.0)
        u_full = sm.update(True, True, [], [True, True, True, True], [(2, 3)], True, now=15.1)
        self.assertEqual(u_full.slots_payload, "0000")
        types = {a["type"] for a in u_full.new_alerts}
        self.assertIn("lot_full", types)
        self.assertIn("car_straddling", types)


class TestFlaskDashboard(unittest.TestCase):
    def test_routes_and_shutdown_stops_active_sessions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            url = f"sqlite:///{(Path(tmpdir) / 'web_test.db').as_posix()}"
            pipeline = ParkingPipeline(enable_mqtt=False, database_url_override=url)
            try:
                app = create_app(pipeline)
                client = app.test_client()

                resp = client.get("/")
                self.assertEqual(resp.status_code, 200)
                html = resp.get_data(as_text=True)
                self.assertIn("Bãi Đỗ Xe Thông Minh", html)
                self.assertIn("Quản lý lượt đỗ xe theo ID", html)

                status_resp = client.get("/api/status")
                self.assertEqual(status_resp.status_code, 200)
                data = status_resp.get_json()
                self.assertIn("database", data)
                self.assertIn("sessions", data)

                # Start a stay, then stop pipeline -> must freeze active vehicle timer!
                pipeline.session_store.start_session(slot=1)
                pipeline.stop()

                verify_store = ParkingSessionStore(database_url=url, auto_create_tables=True)
                try:
                    rows = verify_store.list_sessions()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["status"], "completed")
                    self.assertEqual(rows[0]["end_reason"], "system_shutdown")
                finally:
                    verify_store.dispose()
            finally:
                pipeline.stop()


if __name__ == "__main__":
    unittest.main()
