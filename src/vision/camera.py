"""Threaded OpenCV camera capture with automatic reconnection."""

from __future__ import annotations

import platform
import threading
import time
from typing import Optional, Union

import cv2
import numpy as np


CameraSource = Union[int, str]


def parse_camera_source(value: Union[int, str]) -> CameraSource:
    if isinstance(value, int):
        return value
    text = str(value).strip()
    return int(text) if text.isdigit() else text


class CameraStream:
    """Continuously grabs frames on a background thread so MJPEG stays smooth."""

    def __init__(
        self,
        source: CameraSource = 0,
        width: int = 1280,
        height: int = 720,
        reconnect_interval: float = 2.0,
    ) -> None:
        self.source: CameraSource = parse_camera_source(source)
        self.width = int(width)
        self.height = int(height)
        self.reconnect_interval = float(reconnect_interval)

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._frame: Optional[np.ndarray] = None
        self._last_frame_time: float = 0.0
        self._fps: float = 0.0
        self._connected: bool = False

    def start(self) -> "CameraStream":
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._capture_loop, name="CameraStream", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def _open_capture(self) -> cv2.VideoCapture:
        if isinstance(self.source, int) and platform.system() == "Windows":
            cap = cv2.VideoCapture(self.source, cv2.CAP_DSHOW)
        else:
            cap = cv2.VideoCapture(self.source)

        if cap.isOpened():
            if self.width > 0:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            if self.height > 0:
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _capture_loop(self) -> None:
        cap: Optional[cv2.VideoCapture] = None
        consecutive_failures = 0
        prev_time = time.monotonic()

        while not self._stop_event.is_set():
            if cap is None or not cap.isOpened():
                with self._lock:
                    self._connected = False
                cap = self._open_capture()
                if not cap.isOpened():
                    cap.release()
                    cap = None
                    time.sleep(self.reconnect_interval)
                    continue
                consecutive_failures = 0

            ret, frame = cap.read()
            if not ret or frame is None:
                consecutive_failures += 1
                if consecutive_failures >= 15:
                    with self._lock:
                        self._connected = False
                    cap.release()
                    cap = None
                    time.sleep(self.reconnect_interval)
                else:
                    time.sleep(0.05)
                continue

            consecutive_failures = 0
            now = time.monotonic()
            dt = now - prev_time
            prev_time = now

            with self._lock:
                self._frame = frame
                self._last_frame_time = now
                self._connected = True
                if dt > 0:
                    inst_fps = 1.0 / dt
                    self._fps = inst_fps if self._fps == 0.0 else (0.9 * self._fps + 0.1 * inst_fps)

        if cap is not None:
            cap.release()
        with self._lock:
            self._connected = False

    def get_frame(self) -> tuple[Optional[np.ndarray], float, bool]:
        """Return (frame_copy, fps, is_connected)."""
        with self._lock:
            stale = (time.monotonic() - self._last_frame_time) > max(2.5, self.reconnect_interval + 1.0)
            connected = self._connected and (self._frame is not None) and not stale
            frame = None if self._frame is None else self._frame.copy()
            fps = self._fps if connected else 0.0
            return frame, fps, connected
