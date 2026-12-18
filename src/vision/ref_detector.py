"""Phase 1 detector: compare warped parking slots against an empty-lot reference image."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

import cv2
import numpy as np

from .detector_base import BaseDetector, DetectionResult


class ReferenceDetector(BaseDetector):
    """Compares each slot ROI against a saved empty-lot reference image."""

    def __init__(
        self,
        reference_path: str | Path,
        diff_threshold: int = 30,
        occupied_ratio: float = 0.14,
        straddle_ratio: float = 0.20,
    ) -> None:
        self.reference_path = Path(reference_path)
        self.diff_threshold = int(diff_threshold)
        self.occupied_ratio = float(occupied_ratio)
        self.straddle_ratio = float(straddle_ratio)

        self._ref_gray: Optional[np.ndarray] = None
        self._kernel = np.ones((5, 5), np.uint8)
        self.load_reference()

    @property
    def name(self) -> str:
        return "reference"

    @property
    def has_reference(self) -> bool:
        return self._ref_gray is not None

    @staticmethod
    def _preprocess(frame: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(gray, (7, 7), 0)

    def load_reference(self) -> bool:
        if not self.reference_path.exists():
            self._ref_gray = None
            return False
        img = cv2.imread(str(self.reference_path))
        if img is None:
            self._ref_gray = None
            return False
        self._ref_gray = self._preprocess(img)
        return True

    def capture_reference(self, warped_frame: np.ndarray) -> bool:
        """Save the given warped empty-lot frame as the new reference image."""
        self.reference_path.parent.mkdir(parents=True, exist_ok=True)
        ok = cv2.imwrite(str(self.reference_path), warped_frame)
        if ok:
            self._ref_gray = self._preprocess(warped_frame)
        return ok

    def update_params(
        self,
        diff_threshold: Optional[int] = None,
        occupied_ratio: Optional[float] = None,
        straddle_ratio: Optional[float] = None,
    ) -> None:
        if diff_threshold is not None:
            self.diff_threshold = max(5, min(150, int(diff_threshold)))
        if occupied_ratio is not None:
            self.occupied_ratio = max(0.02, min(0.80, float(occupied_ratio)))
        if straddle_ratio is not None:
            self.straddle_ratio = max(0.05, min(0.80, float(straddle_ratio)))

    def detect(
        self,
        warped_frame: np.ndarray,
        slot_rects: Sequence[Sequence[int]],
    ) -> DetectionResult:
        n_slots = len(slot_rects)
        if self._ref_gray is None:
            return DetectionResult(
                occupied=[False] * n_slots,
                scores=[0.0] * n_slots,
                straddling_pairs=[],
                ready=False,
                status_note="Chưa có ảnh mẫu bãi trống — hãy bấm chụp ảnh mẫu!",
            )

        curr_gray = self._preprocess(warped_frame)
        ref_gray = self._ref_gray
        if ref_gray.shape != curr_gray.shape:
            ref_gray = cv2.resize(ref_gray, (curr_gray.shape[1], curr_gray.shape[0]))

        diff = cv2.absdiff(curr_gray, ref_gray)
        _, mask = cv2.threshold(diff, self.diff_threshold, 255, cv2.THRESH_BINARY)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self._kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, self._kernel)

        h_img, w_img = mask.shape[:2]
        occupied: list[bool] = []
        scores: list[float] = []

        clamped_rects: list[tuple[int, int, int, int]] = []
        for rect in slot_rects:
            x, y, w, h = [int(v) for v in rect]
            x1 = max(0, min(w_img - 1, x))
            y1 = max(0, min(h_img - 1, y))
            x2 = max(x1 + 1, min(w_img, x + w))
            y2 = max(y1 + 1, min(h_img, y + h))
            clamped_rects.append((x1, y1, x2, y2))

            roi = mask[y1:y2, x1:x2]
            area = max(1, (x2 - x1) * (y2 - y1))
            ratio = float(cv2.countNonZero(roi)) / float(area)
            scores.append(round(ratio, 4))
            occupied.append(ratio >= self.occupied_ratio)

        straddling_pairs = self._detect_straddling(mask, clamped_rects)

        return DetectionResult(
            occupied=occupied,
            scores=scores,
            straddling_pairs=straddling_pairs,
            ready=True,
            status_note="Đang hoạt động (So sánh ảnh mẫu)",
        )

    def _detect_straddling(
        self,
        mask: np.ndarray,
        rects: list[tuple[int, int, int, int]],
    ) -> list[tuple[int, int]]:
        """Detect a single car blob crossing the divider line between adjacent slots."""
        straddling: list[tuple[int, int]] = []
        h_img, w_img = mask.shape[:2]

        for i in range(len(rects) - 1):
            lx1, ly1, lx2, ly2 = rects[i]
            rx1, ry1, rx2, ry2 = rects[i + 1]

            lw = max(1, lx2 - lx1)
            rw = max(1, rx2 - rx1)

            # Build a window covering the inner ~25% of both neighboring slots plus any gap
            mid_x = (lx2 + rx1) // 2
            bx1 = max(0, lx2 - int(0.25 * lw))
            bx2 = min(w_img, rx1 + int(0.25 * rw))
            by1 = max(0, min(ly1, ry1))
            by2 = min(h_img, max(ly2, ry2))

            if bx2 <= bx1 + 4 or by2 <= by1 + 4:
                continue

            band = mask[by1:by2, bx1:bx2]
            band_area = max(1, (bx2 - bx1) * (by2 - by1))
            band_ratio = float(cv2.countNonZero(band)) / float(band_area)
            if band_ratio < self.straddle_ratio:
                continue

            # Confirm a single connected object actually bridges across the divider midpoint
            num_labels, _, stats, _ = cv2.connectedComponentsWithStats(band, connectivity=8)
            rel_mid = mid_x - bx1
            margin = max(6, int(0.12 * (bx2 - bx1)))

            for label in range(1, num_labels):
                cx = stats[label, cv2.CC_STAT_LEFT]
                cw = stats[label, cv2.CC_STAT_WIDTH]
                area = stats[label, cv2.CC_STAT_AREA]
                if area < int(0.10 * band_area):
                    continue
                if cx < (rel_mid - margin) and (cx + cw) > (rel_mid + margin):
                    straddling.append((i + 1, i + 2))
                    break

        return straddling
