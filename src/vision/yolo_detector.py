"""YOLO11n object detector behind the shared BaseDetector interface.

Supports both:
  - Pretrained COCO `yolo11n.pt` (automatically filters to vehicle classes: car/truck/bus)
  - Custom fine-tuned single-class `car` model (automatically detects class 0)
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional, Sequence

import numpy as np

from .detector_base import BaseDetector, DetectionResult


class YoloDetector(BaseDetector):
    """Runs YOLO11n on warped top-down images to distinguish real cars from non-car objects."""

    def __init__(
        self,
        model_path: str | Path = "models/yolo11n.pt",
        confidence: float = 0.25,
        allowed_classes: Iterable[str] = ("car", "truck", "bus"),
        slot_overlap_threshold: float = 0.20,
        imgsz: int = 640,
    ) -> None:
        self.model_path = Path(model_path)
        self.confidence = max(0.05, min(0.95, float(confidence)))
        self.allowed_classes = {c.strip().lower() for c in allowed_classes}
        self.slot_overlap_threshold = float(slot_overlap_threshold)
        self.imgsz = int(imgsz)

        self._model = None
        self._class_names: dict[int, str] = {}
        self._allowed_ids: Optional[list[int]] = None
        self._load_error: Optional[str] = None
        self._load_model()

    @property
    def name(self) -> str:
        return "yolo"

    @property
    def is_ready(self) -> bool:
        return self._model is not None

    def update_params(self, confidence: Optional[float] = None) -> None:
        if confidence is not None:
            self.confidence = max(0.05, min(0.95, float(confidence)))

    def _load_model(self) -> None:
        if not self.model_path.exists():
            self._load_error = (
                f"Không tìm thấy trọng số YOLO: {self.model_path.name}. "
                "Hãy chạy `python scripts/download_yolo.py`."
            )
            return
        try:
            from ultralytics import YOLO

            self._model = YOLO(str(self.model_path))
            names = getattr(self._model, "names", {})
            if isinstance(names, dict):
                self._class_names = {int(k): str(v) for k, v in names.items()}
            elif isinstance(names, (list, tuple)):
                self._class_names = {i: str(v) for i, v in enumerate(names)}
            else:
                self._class_names = {0: "car"}

            # Single-class custom fine-tuned model -> accept class 0 directly
            if len(self._class_names) == 1:
                self._allowed_ids = list(self._class_names.keys())
            else:
                matched = [
                    cid
                    for cid, cname in self._class_names.items()
                    if cname.strip().lower() in self.allowed_classes
                ]
                self._allowed_ids = matched if matched else [2, 5, 7]

            self._load_error = None
        except Exception as exc:
            self._model = None
            self._load_error = f"Lỗi nạp model YOLO11n: {exc}"

    @staticmethod
    def _intersection_area(
        a: tuple[float, float, float, float],
        b: tuple[float, float, float, float],
    ) -> float:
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

        results = self._model.predict(
            warped_frame,
            conf=self.confidence,
            classes=self._allowed_ids,
            imgsz=self.imgsz,
            device="cpu",
            verbose=False,
        )

        car_boxes: list[tuple[int, int, int, int, float, str]] = []
        if results and results[0].boxes is not None:
            for box in results[0].boxes:
                xyxy = box.xyxy[0].cpu().numpy()
                conf = float(box.conf[0].cpu().numpy())
                cls_id = int(box.cls[0].cpu().numpy())
                label = self._class_names.get(cls_id, "car")
                car_boxes.append((int(xyxy[0]), int(xyxy[1]), int(xyxy[2]), int(xyxy[3]), conf, label))

        slot_xyxy = [(r[0], r[1], r[0] + r[2], r[1] + r[3]) for r in slot_rects]
        occupied = [False] * n_slots
        scores = [0.0] * n_slots
        straddling_set: set[tuple[int, int]] = set()

        for bx1, by1, bx2, by2, conf, _label in car_boxes:
            box_area = max(1.0, float((bx2 - bx1) * (by2 - by1)))
            bcx = 0.5 * (bx1 + bx2)
            bcy = 0.5 * (by1 + by2)
            box_slot_shares: list[float] = []

            for i, srect in enumerate(slot_xyxy):
                sx1, sy1, sx2, sy2 = srect
                inter = self._intersection_area((bx1, by1, bx2, by2), srect)
                slot_area = max(1.0, float((sx2 - sx1) * (sy2 - sy1)))
                overlap_ratio = inter / slot_area
                box_share = inter / box_area
                box_slot_shares.append(box_share)

                center_inside = (sx1 <= bcx <= sx2) and (sy1 <= bcy <= sy2)
                if center_inside or overlap_ratio >= self.slot_overlap_threshold or box_share >= 0.40:
                    occupied[i] = True
                    if conf > scores[i]:
                        scores[i] = round(conf, 4)

            # Single vehicle bounding box significantly overlapping two adjacent slots -> straddling
            for i in range(n_slots - 1):
                if box_slot_shares[i] >= 0.25 and box_slot_shares[i + 1] >= 0.25:
                    straddling_set.add((i + 1, i + 2))

        mode_label = "YOLO11n (1-class custom)" if len(self._class_names) == 1 else "YOLO11n (COCO pretrained)"
        return DetectionResult(
            occupied=occupied,
            scores=scores,
            straddling_pairs=sorted(straddling_set),
            ready=True,
            status_note=f"Đang hoạt động — {mode_label} ({self.model_path.name})",
            boxes=car_boxes,
        )
