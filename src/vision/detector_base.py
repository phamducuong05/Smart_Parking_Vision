"""Shared detector interface for Phase 1 (reference) and Phase 2 (YOLO11n)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np


@dataclass
class DetectionResult:
    occupied: list[bool]
    scores: list[float]
    straddling_pairs: list[tuple[int, int]] = field(default_factory=list)
    ready: bool = True
    status_note: str = ""
    boxes: list[tuple[int, int, int, int, float]] = field(default_factory=list)


class BaseDetector(ABC):
    """Common interface implemented by both ReferenceDetector and YoloDetector."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable detector identifier."""

    @abstractmethod
    def detect(
        self,
        warped_frame: np.ndarray,
        slot_rects: Sequence[Sequence[int]],
    ) -> DetectionResult:
        """Analyze a warped top-down lot image and return per-slot occupancy."""
