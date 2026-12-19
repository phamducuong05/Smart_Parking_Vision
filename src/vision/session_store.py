"""Persistent parking session manager: tracks vehicle ID, arrival/departure time, and duration."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import threading
from typing import Any, Optional


def local_now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def format_duration_vi(total_seconds: int) -> str:
    """Format elapsed seconds into concise, readable Vietnamese text."""
    sec = max(0, int(total_seconds))
    hours, rem = divmod(sec, 3600)
    minutes, seconds = divmod(rem, 60)

    if hours > 0:
        return f"{hours} giờ {minutes:02d} phút {seconds:02d} giây"
    if minutes > 0:
        return f"{minutes} phút {seconds:02d} giây"
    return f"{seconds} giây"


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.astimezone()
    return dt


class ParkingSessionStore:
    """
    Stores every parking stay as a unique ID (XE-0001, XE-0002, ...):
      - id: unique session ID
      - slot: 1..4
      - status: 'parked' | 'completed'
      - arrived_at: ISO-8601 timestamp
      - left_at: ISO-8601 timestamp or None
      - duration_seconds: integer seconds held
      - duration_text: human-readable Vietnamese duration
    """

    def __init__(self, storage_path: str | Path, id_prefix: str = "XE") -> None:
        self.storage_path = Path(storage_path)
        self.id_prefix = id_prefix.strip() or "XE"
        self._lock = threading.Lock()
        self._next_seq: int = 1
        self._sessions: list[dict[str, Any]] = []  # newest first
        self._load()

    def _load(self) -> None:
        if not self.storage_path.exists():
            return
        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw_sessions = data.get("sessions", []) if isinstance(data, dict) else []
            self._next_seq = max(1, int(data.get("next_seq", len(raw_sessions) + 1))) if isinstance(data, dict) else 1

            # Close any stale 'parked' sessions left open from an abrupt previous shutdown
            now_dt = local_now()
            cleaned: list[dict[str, Any]] = []
            dirty = False
            for s in raw_sessions:
                item = dict(s)
                if item.get("status") == "parked":
                    arrived_dt = _parse_iso(item["arrived_at"])
                    dur = max(0, int(round((now_dt - arrived_dt).total_seconds())))
                    item["status"] = "completed"
                    item["left_at"] = now_dt.isoformat(timespec="seconds")
                    item["duration_seconds"] = dur
                    item["duration_text"] = format_duration_vi(dur)
                    item["note"] = "Tự chốt khi khởi động lại hệ thống"
                    dirty = True
                cleaned.append(item)

            self._sessions = cleaned
            if dirty:
                self._save_locked()
        except Exception as exc:
            print(f"[SESSION] Could not load {self.storage_path}: {exc}")
            self._sessions = []
            self._next_seq = 1

    def _save_locked(self) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "next_seq": self._next_seq,
            "updated_at": local_now().isoformat(timespec="seconds"),
            "sessions": self._sessions,
        }
        tmp_path = self.storage_path.with_suffix(self.storage_path.suffix + ".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        tmp_path.replace(self.storage_path)

    def _next_id_locked(self) -> str:
        sid = f"{self.id_prefix}-{self._next_seq:04d}"
        self._next_seq += 1
        return sid

    def _find_active_locked(self, slot: int) -> Optional[dict[str, Any]]:
        for s in self._sessions:
            if s.get("slot") == slot and s.get("status") == "parked":
                return s
        return None

    def start_session(self, slot: int, arrived_at: Optional[datetime] = None) -> dict[str, Any]:
        """Start a new parking session on a slot (or return existing active one)."""
        dt = arrived_at or local_now()
        with self._lock:
            existing = self._find_active_locked(slot)
            if existing is not None:
                return dict(existing)

            record: dict[str, Any] = {
                "id": self._next_id_locked(),
                "slot": int(slot),
                "status": "parked",
                "arrived_at": dt.isoformat(timespec="seconds"),
                "left_at": None,
                "duration_seconds": 0,
                "duration_text": "0 giây",
            }
            self._sessions.insert(0, record)
            self._save_locked()
            return dict(record)

    def end_session(self, slot: int, left_at: Optional[datetime] = None) -> Optional[dict[str, Any]]:
        """Complete the active session on a slot, recording departure time & total duration."""
        dt = left_at or local_now()
        with self._lock:
            active = self._find_active_locked(slot)
            if active is None:
                return None

            arrived_dt = _parse_iso(active["arrived_at"])
            dur = max(0, int(round((dt - arrived_dt).total_seconds())))
            active["status"] = "completed"
            active["left_at"] = dt.isoformat(timespec="seconds")
            active["duration_seconds"] = dur
            active["duration_text"] = format_duration_vi(dur)
            self._save_locked()
            return dict(active)

    def _materialize(self, session: dict[str, Any], now_dt: datetime) -> dict[str, Any]:
        item = dict(session)
        if item.get("status") == "parked":
            arrived_dt = _parse_iso(item["arrived_at"])
            dur = max(0, int(round((now_dt - arrived_dt).total_seconds())))
            item["duration_seconds"] = dur
            item["duration_text"] = format_duration_vi(dur)
        return item

    def get_active_by_slot(self, now: Optional[datetime] = None) -> dict[str, dict[str, Any]]:
        now_dt = now or local_now()
        with self._lock:
            active: dict[str, dict[str, Any]] = {}
            for s in self._sessions:
                if s.get("status") == "parked":
                    active[str(s["slot"])] = self._materialize(s, now_dt)
            return active

    def list_sessions(self, limit: int = 100, now: Optional[datetime] = None) -> list[dict[str, Any]]:
        now_dt = now or local_now()
        with self._lock:
            return [self._materialize(s, now_dt) for s in self._sessions[:limit]]

    def get_summary(self, now: Optional[datetime] = None) -> dict[str, Any]:
        now_dt = now or local_now()
        with self._lock:
            materialized = [self._materialize(s, now_dt) for s in self._sessions]

        total = len(materialized)
        active_count = sum(1 for s in materialized if s["status"] == "parked")
        completed = [s for s in materialized if s["status"] == "completed"]
        avg_sec = int(round(sum(s["duration_seconds"] for s in completed) / len(completed))) if completed else 0

        per_slot: dict[str, dict[str, Any]] = {}
        for slot_num in range(1, 5):
            slot_items = [s for s in materialized if s["slot"] == slot_num]
            total_sec = sum(s["duration_seconds"] for s in slot_items)
            per_slot[str(slot_num)] = {
                "count": len(slot_items),
                "total_seconds": total_sec,
                "total_text": format_duration_vi(total_sec),
            }

        return {
            "total_sessions": total,
            "active_count": active_count,
            "completed_count": len(completed),
            "avg_duration_seconds": avg_sec,
            "avg_duration_text": format_duration_vi(avg_sec) if completed else "—",
            "per_slot": per_slot,
        }

    def clear_completed(self) -> int:
        """Delete completed sessions while keeping currently parked vehicles intact."""
        with self._lock:
            before = len(self._sessions)
            self._sessions = [s for s in self._sessions if s.get("status") == "parked"]
            removed = before - len(self._sessions)
            self._save_locked()
            return removed

    def export_csv(self) -> str:
        """Export all recorded sessions as UTF-8 BOM CSV (Excel-friendly Vietnamese)."""
        sessions = self.list_sessions(limit=10000)
        buf = io.StringIO()
        buf.write("\ufeff")  # UTF-8 BOM so Microsoft Excel displays Vietnamese cleanly
        writer = csv.writer(buf)
        writer.writerow([
            "Ma ID",
            "O do",
            "Trang thai",
            "Thoi gian den",
            "Thoi gian roi di",
            "Thoi gian giu cho (giay)",
            "Thoi gian giu cho",
        ])
        for s in sessions:
            writer.writerow([
                s["id"],
                f"Ô {s['slot']}",
                "Đang đỗ" if s["status"] == "parked" else "Đã rời đi",
                s["arrived_at"],
                s["left_at"] or "",
                s["duration_seconds"],
                s["duration_text"],
            ])
        return buf.getvalue()
