"""Phase 2 (optional) detector: YOLO11n trained on single class 'car' on warped frames."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

import numpy as np

from .detector_base import BaseDetector, DetectionResult


class YoloDetector(BaseDetector):
    """YOLO11n detector behind the same BaseDetector interface as ReferenceDetector."""

    def __init__(
        self,
        model_path: str | Path,
        confidence: float = 0.35,
        slot_overlap_threshold: float = 0.25,
    ) -> None:
        self.model_path = Path(model_path)
        self.confidence = float(confidence)
        self.slot_overlap_threshold = float(slot_overlap_threshold)
        self._model = None
        self._load_error: Optional[str] = None
        self._load_model()

    @property
    def name(self) -> str:
        return "yolo"

    def _load_model(self) -> None:
        if not self.model_path.exists():
            self._load_error = f"Không tìm thấy file model YOLO: {self.model_path}"
            return
        try:
            from ultralytics import YOLO  # Lazy import so Phase 1 needs no torch/ultralytics

            self._model = YOLO(str(self.model_path))
            self._load_error = None
        except Exception as exc:
            self._model = None
            self._load_error = f"Lỗi nạp YOLO11n: {exc}"

    @staticmethod
    def _intersection_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
        x1 = max(a[0], b[0])
        y1 = max(a[1], b[1])
        x2 = min(a[2], b[2])
        y2 = min(a[3], b[3])
        if x2 <= x1 or y2 <= y1:
            return 0.0
        return (x2 - x1) * (y2 - y1)

    def detect(
        self,
        warped_frame: np.ndarray,
        slot_rects: Sequence[Sequence[int]],
    ) -> DetectionResult:
        n_slots = len(slot_rects)
        if self._model is None:
            return DetectionResult(
                occupied=[False] * n_slots,
                scores=[0.0] * n_slots,
                straddling_pairs=[],
                ready=False,
                status_note=self._load_error or "Model YOLO11n chưa sẵn sàng",
            )

        results = self._model.predict(warped_frame, conf=self.confidence, verbose=False)
        car_boxes: list[tuple[int, int, int, int, float]] = []

        if results and results[0].boxes is not None:
            for box in results[0].boxes:
                xyxy = box.xyxy[0].cpu().numpy()
                conf = float(box.conf[0].cpu().numpy())
                car_boxes.append((int(xyxy[0]), int(xyxy[1]), int(xyxy[2]), int(xyxy[3]), conf))

        slot_xyxy = [(r[0], r[1], r[0] + r[2], r[1] + r[3]) for r in slot_rects]
        occupied = [False] * n_slots
        scores = [0.0] * n_slots
        straddling_set: set[tuple[int, int]] = set()

        for bx1, by1, bx2, by2, conf in car_boxes:
            box_area = max(1.0, float((bx2 - bx1) * (by2 - by1)))
            box_slot_shares: list[float] = []

            for i, srect in enumerate(slot_xyxy):
                inter = self._intersection_area((bx1, by1, bx2, by2), srect)
                slot_area = max(1.0, float((srect[2] - srect[0]) * (srect[3] - srect[1])))
                overlap_ratio = inter / slot_area
                box_share = inter / box_area
                box_slot_shares.append(box_share)

                if overlap_ratio > scores[i]:
                    scores[i] = round(overlap_ratio, 4)
                if overlap_ratio >= self.slot_overlap_threshold or box_share >= 0.45:
                    occupied[i] = True

            # A single car box overlapping >= 25% of its area into two adjacent slots -> straddling
            for i in range(n_slots - 1):
                if box_slot_shares[i] >= 0.25 and box_slot_shares[i + 1] >= 0.25:
                    straddling_set.add((i + 1, i + 2))

        return DetectionResult(
            occupied=occupied,
            scores=scores,
            straddling_pairs=sorted(straddling_set),
            ready=True,
            status_note="Đang hoạt động (YOLO11n)",
            boxes=car_boxes,
        )
