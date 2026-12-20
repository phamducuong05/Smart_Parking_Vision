"""Configuration helper for Smart Parking Vision."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "camera": {
        "source": 0,
        "width": 1280,
        "height": 720,
        "reconnect_interval": 2.0,
    },
    "mqtt": {
        "broker": "broker.hivemq.com",
        "port": 1883,
        "ws_url": "wss://broker.hivemq.com:8884/mqtt",
        "prefix": "baido_spv_8842",
    },
    "warp": {
        "width": 800,
        "height": 400,
    },
    "slots": [
        [55, 70, 155, 260],
        [230, 70, 155, 260],
        [415, 70, 155, 260],
        [590, 70, 155, 260],
    ],
    "detector": {
        "type": "reference",
        "reference_image": "data/reference.jpg",
        "diff_threshold": 30,
        "occupied_ratio": 0.14,
        "straddle_ratio": 0.20,
        "debounce_seconds": 1.0,
        "detect_fps": 5.0,
        "yolo_model": "models/yolo11n.pt",
        "yolo_confidence": 0.25,
        "yolo_classes": ["car", "truck", "bus"],
    },
    "web": {
        "host": "0.0.0.0",
        "port": 5000,
        "jpeg_quality": 80,
    },
    "storage": {
        "id_prefix": "XE",
        "camera_lost_policy": "pause_and_timeout",
        "camera_lost_timeout_seconds": 30.0,
        "heartbeat_seconds": 5.0,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def load_config(path: Path | str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    cfg_path = Path(path)
    if not cfg_path.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    with open(cfg_path, "r", encoding="utf-8") as f:
        user_cfg = json.load(f)
    return _deep_merge(DEFAULT_CONFIG, user_cfg)


def save_config(cfg: dict[str, Any], path: Path | str = DEFAULT_CONFIG_PATH) -> None:
    cfg_path = Path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def resolve_project_path(rel_or_abs: str | Path) -> Path:
    p = Path(rel_or_abs)
    return p if p.is_absolute() else (PROJECT_ROOT / p)
