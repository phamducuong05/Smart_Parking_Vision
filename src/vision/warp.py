"""ArUco DICT_4X4_50 detection and top-down perspective warping."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np


REQUIRED_IDS = (0, 1, 2, 3)  # 0: top-left, 1: top-right, 2: bottom-right, 3: bottom-left


@dataclass
class WarpResult:
    warped: Optional[np.ndarray] = None
    all_found: bool = False
    found_ids: list[int] = field(default_factory=list)
    missing_ids: list[int] = field(default_factory=lambda: list(REQUIRED_IDS))
    centers: dict[int, tuple[float, float]] = field(default_factory=dict)
    corners_by_id: dict[int, np.ndarray] = field(default_factory=dict)


class ArucoWarper:
    """Detects ArUco markers 0..3 and warps the lot to a fixed top-down image."""

    def __init__(self, warp_width: int = 800, warp_height: int = 400) -> None:
        self.warp_width = int(warp_width)
        self.warp_height = int(warp_height)

        self._dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        self._parameters = cv2.aruco.DetectorParameters()
        # Slightly tune adaptive thresholding for cardboard/indoor tabletop lighting
        self._parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        self._detector = cv2.aruco.ArucoDetector(self._dictionary, self._parameters)

        self._dst_points = np.array(
            [
                [0, 0],
                [self.warp_width - 1, 0],
                [self.warp_width - 1, self.warp_height - 1],
                [0, self.warp_height - 1],
            ],
            dtype=np.float32,
        )

    def detect_and_warp(self, frame: np.ndarray) -> WarpResult:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        corners, ids, _ = self._detector.detectMarkers(gray)

        centers: dict[int, tuple[float, float]] = {}
        corners_by_id: dict[int, np.ndarray] = {}

        if ids is not None:
            for marker_corners, raw_id in zip(corners, ids.flatten()):
                marker_id = int(raw_id)
                if marker_id in REQUIRED_IDS:
                    pts = marker_corners.reshape(4, 2)
                    cx = float(np.mean(pts[:, 0]))
                    cy = float(np.mean(pts[:, 1]))
                    centers[marker_id] = (cx, cy)
                    corners_by_id[marker_id] = pts

        found_ids = [mid for mid in REQUIRED_IDS if mid in centers]
        missing_ids = [mid for mid in REQUIRED_IDS if mid not in centers]
        all_found = len(missing_ids) == 0

        warped = None
        if all_found:
            src_points = np.array([centers[mid] for mid in REQUIRED_IDS], dtype=np.float32)
            matrix = cv2.getPerspectiveTransform(src_points, self._dst_points)
            warped = cv2.warpPerspective(frame, matrix, (self.warp_width, self.warp_height))

        return WarpResult(
            warped=warped,
            all_found=all_found,
            found_ids=found_ids,
            missing_ids=missing_ids,
            centers=centers,
            corners_by_id=corners_by_id,
        )

    @staticmethod
    def draw_markers(frame: np.ndarray, result: WarpResult) -> np.ndarray:
        """Draw detected ArUco boxes, IDs, centers, and bounding quad on raw frame."""
        vis = frame.copy()

        for marker_id, pts in result.corners_by_id.items():
            poly = pts.astype(np.int32).reshape((-1, 1, 2))
            cv2.polylines(vis, [poly], True, (0, 255, 0), 2, cv2.LINE_AA)
            cx, cy = int(result.centers[marker_id][0]), int(result.centers[marker_id][1])
            cv2.circle(vis, (cx, cy), 5, (0, 0, 255), -1)
            cv2.putText(
                vis,
                f"ID {marker_id}",
                (cx - 25, cy - 12),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 255),
                2,
                cv2.LINE_AA,
            )

        if result.all_found:
            quad = np.array(
                [[int(result.centers[mid][0]), int(result.centers[mid][1])] for mid in REQUIRED_IDS],
                dtype=np.int32,
            ).reshape((-1, 1, 2))
            cv2.polylines(vis, [quad], True, (255, 200, 0), 2, cv2.LINE_AA)

        return vis
