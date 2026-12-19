"""Database-backed parking session & event store (PostgreSQL / Neon / SQLite)."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
from pathlib import Path
import threading
from typing import Any, Optional

from sqlalchemy import desc, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from src.core.config import PROJECT_ROOT, get_settings
from src.core.db import Base, build_session_factory, check_connection, get_session
from src.models.parking_event import ParkingEvent
from src.models.parking_session import ParkingSession


END_REASON_LABELS_VI = {
    "normal_departure": "Xe rời bãi bình thường",
    "system_shutdown": "Hệ thống tắt — tự dừng tính giờ",
    "crash_recovery": "Phục hồi sau tắt đột ngột",
    "camera_lost_timeout": "Mất camera quá hạn — tự dừng tính giờ",
    "camera_lost_left": "Xe rời đi trong lúc mất camera",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_local_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return ensure_utc(dt).astimezone().isoformat(timespec="seconds")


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


def _net_held_seconds(
    arrived_at: datetime,
    end_at: datetime,
    paused_seconds: int = 0,
) -> int:
    gross = int(round((ensure_utc(end_at) - ensure_utc(arrived_at)).total_seconds()))
    return max(0, gross - max(0, int(paused_seconds)))


class ParkingSessionStore:
    """
    Persistent SQLAlchemy store for `parking_sessions` and `parking_events`.

    Supports:
      - Local PostgreSQL via Docker Compose (`compose.yaml`)
      - Cloud PostgreSQL via Neon (`DATABASE_URL` in `.env`)
      - SQLite (unit tests or optional offline fallback when Postgres is not started)
    """

    def __init__(
        self,
        database_url: Optional[str] = None,
        id_prefix: str = "XE",
        auto_create_tables: bool = False,
        auto_sqlite_fallback: Optional[bool] = None,
    ) -> None:
        settings = get_settings()
        self.id_prefix = id_prefix.strip() or "XE"
        self._lock = threading.Lock()
        self.is_fallback = False

        target_url = (database_url or settings.database_url).strip()
        allow_fallback = (
            settings.auto_sqlite_fallback
            if auto_sqlite_fallback is None
            else bool(auto_sqlite_fallback)
        )

        self.engine: Engine
        self.session_factory: sessionmaker[Session]
        self.database_url: str
        self.backend_label: str

        self.engine, self.session_factory = build_session_factory(target_url)
        self.database_url = target_url
        ok, err = check_connection(self.engine)

        if not ok and allow_fallback and not target_url.startswith("sqlite"):
            self.engine.dispose()
            fallback_path = PROJECT_ROOT / "data" / "smart_parking_fallback.db"
            fallback_path.parent.mkdir(parents=True, exist_ok=True)
            fallback_url = f"sqlite:///{fallback_path.as_posix()}"
            print(
                f"[DB] Không kết nối được PostgreSQL ({err}).\n"
                f"[DB] Tạm chuyển sang SQLite local: {fallback_path}\n"
                f"[DB] Để dùng PostgreSQL Docker: chạy `docker compose up -d db && alembic upgrade head`"
            )
            self.engine, self.session_factory = build_session_factory(fallback_url)
            self.database_url = fallback_url
            self.is_fallback = True
            self.backend_label = "SQLite (Offline Fallback)"
            Base.metadata.create_all(self.engine)
        else:
            if not ok:
                raise RuntimeError(f"Không kết nối được database ({target_url}): {err}")
            self.backend_label = self._detect_backend_label(target_url)
            if auto_create_tables or target_url.startswith("sqlite"):
                Base.metadata.create_all(self.engine)
            else:
                inspector = inspect(self.engine)
                if not inspector.has_table("parking_sessions"):
                    print(
                        "[DB] Chưa thấy bảng `parking_sessions` trong PostgreSQL — "
                        "tự tạo bảng tạm thời (khuyên dùng `alembic upgrade head`)."
                    )
                    Base.metadata.create_all(self.engine)

        print(f"[DB] Connected -> {self.backend_label}")
        self.recover_orphaned_sessions()

    @staticmethod
    def _detect_backend_label(url: str) -> str:
        low = url.lower()
        if low.startswith("sqlite"):
            return "SQLite (Local)"
        if "neon.tech" in low:
            return "PostgreSQL (Neon Cloud)"
        return "PostgreSQL (Docker Local)"

    def dispose(self) -> None:
        self.engine.dispose()

    def _next_code_in_tx(self, db: Session) -> str:
        max_id = db.scalar(select(func.max(ParkingSession.id))) or 0
        seq = int(max_id) + 1
        while True:
            code = f"{self.id_prefix}-{seq:04d}"
            exists = db.scalar(
                select(ParkingSession.id).where(ParkingSession.session_code == code)
            )
            if exists is None:
                return code
            seq += 1

    def _serialize_session(
        self,
        row: ParkingSession,
        now_utc: datetime,
    ) -> dict[str, Any]:
        if row.status == "parked":
            dur = _net_held_seconds(row.arrived_at, now_utc, row.paused_seconds)
        elif row.status == "paused":
            anchor = row.paused_at or row.last_seen_at or now_utc
            dur = _net_held_seconds(row.arrived_at, anchor, row.paused_seconds)
        else:
            dur = int(row.duration_seconds)

        return {
            "id": row.session_code,
            "db_id": row.id,
            "slot": int(row.slot),
            "status": row.status,
            "arrived_at": to_local_iso(row.arrived_at),
            "left_at": to_local_iso(row.left_at),
            "paused_at": to_local_iso(row.paused_at),
            "paused_seconds": int(row.paused_seconds),
            "duration_seconds": dur,
            "duration_text": format_duration_vi(dur),
            "end_reason": row.end_reason,
            "end_reason_text": END_REASON_LABELS_VI.get(row.end_reason or "", ""),
            "note": row.note or "",
        }

    def recover_orphaned_sessions(self) -> int:
        """Close any sessions left open after an abrupt power loss / crash using `last_seen_at`."""
        with self._lock, get_session(self.session_factory) as db:
            orphans = list(
                db.scalars(
                    select(ParkingSession).where(
                        ParkingSession.status.in_(["parked", "paused"])
                    )
                )
            )
            for row in orphans:
                stop_dt = (
                    row.paused_at
                    if (row.status == "paused" and row.paused_at is not None)
                    else (row.last_seen_at or row.arrived_at)
                )
                stop_dt = ensure_utc(stop_dt)
                dur = _net_held_seconds(row.arrived_at, stop_dt, row.paused_seconds)
                row.status = "completed"
                row.left_at = stop_dt
                row.paused_at = None
                row.duration_seconds = dur
                row.end_reason = "crash_recovery"
                row.note = "Hệ thống dừng đột ngột — tự chốt tại mốc hoạt động cuối"
                db.add(
                    ParkingEvent(
                        session_id=row.id,
                        event_type="system_shutdown",
                        slot=row.slot,
                        message=(
                            f"[{row.session_code}] Tự chốt phiên Ô {row.slot} sau tắt đột ngột "
                            f"({format_duration_vi(dur)})"
                        ),
                        occurred_at=stop_dt,
                    )
                )
            return len(orphans)

    def start_session(self, slot: int, arrived_at: Optional[datetime] = None) -> dict[str, Any]:
        """Start a new vehicle stay on `slot` (or return existing active one)."""
        now_dt = ensure_utc(arrived_at or utc_now())
        with self._lock, get_session(self.session_factory) as db:
            existing = db.scalar(
                select(ParkingSession)
                .where(
                    ParkingSession.slot == int(slot),
                    ParkingSession.status.in_(["parked", "paused"]),
                )
                .order_by(desc(ParkingSession.id))
            )
            if existing is not None:
                return self._serialize_session(existing, now_dt)

            code = self._next_code_in_tx(db)
            row = ParkingSession(
                session_code=code,
                slot=int(slot),
                status="parked",
                arrived_at=now_dt,
                left_at=None,
                last_seen_at=now_dt,
                paused_at=None,
                paused_seconds=0,
                duration_seconds=0,
                end_reason=None,
                note=None,
            )
            db.add(row)
            db.flush()
            db.add(
                ParkingEvent(
                    session_id=row.id,
                    event_type="arrived",
                    slot=int(slot),
                    message=f"[{code}] Xe vào Ô {slot}",
                    occurred_at=now_dt,
                )
            )
            return self._serialize_session(row, now_dt)

    def end_session(
        self,
        slot: int,
        left_at: Optional[datetime] = None,
        reason: str = "normal_departure",
        note: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Complete the active/paused session on `slot`, freezing its hold duration."""
        now_dt = ensure_utc(left_at or utc_now())
        with self._lock, get_session(self.session_factory) as db:
            active = db.scalar(
                select(ParkingSession)
                .where(
                    ParkingSession.slot == int(slot),
                    ParkingSession.status.in_(["parked", "paused"]),
                )
                .order_by(desc(ParkingSession.id))
            )
            if active is None:
                return None

            stop_dt = (
                ensure_utc(active.paused_at)
                if (active.status == "paused" and active.paused_at is not None and left_at is None)
                else now_dt
            )
            dur = _net_held_seconds(active.arrived_at, stop_dt, active.paused_seconds)
            active.status = "completed"
            active.left_at = stop_dt
            active.last_seen_at = stop_dt
            active.paused_at = None
            active.duration_seconds = dur
            active.end_reason = reason
            if note:
                active.note = note

            db.add(
                ParkingEvent(
                    session_id=active.id,
                    event_type="left",
                    slot=int(slot),
                    message=f"[{active.session_code}] Xe rời Ô {slot} — Giữ chỗ {format_duration_vi(dur)}",
                    occurred_at=stop_dt,
                )
            )
            return self._serialize_session(active, stop_dt)

    def pause_all_active(
        self,
        paused_at: Optional[datetime] = None,
        note: str = "Tạm dừng tính giờ do mất tín hiệu camera",
    ) -> list[dict[str, Any]]:
        """Freeze timers on all currently parked vehicles when camera disconnects."""
        now_dt = ensure_utc(paused_at or utc_now())
        paused_items: list[dict[str, Any]] = []
        with self._lock, get_session(self.session_factory) as db:
            rows = list(
                db.scalars(
                    select(ParkingSession).where(ParkingSession.status == "parked")
                )
            )
            for row in rows:
                row.status = "paused"
                row.paused_at = now_dt
                row.last_seen_at = now_dt
                row.duration_seconds = _net_held_seconds(row.arrived_at, now_dt, row.paused_seconds)
                row.note = note
                db.add(
                    ParkingEvent(
                        session_id=row.id,
                        event_type="paused",
                        slot=row.slot,
                        message=f"[{row.session_code}] Tạm dừng đồng hồ Ô {row.slot} (mất camera)",
                        occurred_at=now_dt,
                    )
                )
                paused_items.append(self._serialize_session(row, now_dt))
        return paused_items

    def resume_slot(
        self,
        slot: int,
        resumed_at: Optional[datetime] = None,
    ) -> Optional[dict[str, Any]]:
        """Resume a paused session when camera returns and the vehicle is still present."""
        now_dt = ensure_utc(resumed_at or utc_now())
        with self._lock, get_session(self.session_factory) as db:
            row = db.scalar(
                select(ParkingSession)
                .where(
                    ParkingSession.slot == int(slot),
                    ParkingSession.status == "paused",
                )
                .order_by(desc(ParkingSession.id))
            )
            if row is None:
                return None

            gap = 0
            if row.paused_at is not None:
                gap = max(0, int(round((now_dt - ensure_utc(row.paused_at)).total_seconds())))
            row.paused_seconds = int(row.paused_seconds) + gap
            row.paused_at = None
            row.status = "parked"
            row.last_seen_at = now_dt
            row.note = None

            db.add(
                ParkingEvent(
                    session_id=row.id,
                    event_type="resumed",
                    slot=row.slot,
                    message=f"[{row.session_code}] Tiếp tục tính giờ Ô {row.slot} (camera đã hồi phục)",
                    occurred_at=now_dt,
                )
            )
            return self._serialize_session(row, now_dt)

    def close_all_active(
        self,
        reason: str = "system_shutdown",
        note: Optional[str] = None,
        closed_at: Optional[datetime] = None,
        at_paused_time: bool = False,
    ) -> list[dict[str, Any]]:
        """Immediately stop and finalize every active/paused session (e.g. on system shutdown)."""
        now_dt = ensure_utc(closed_at or utc_now())
        closed_items: list[dict[str, Any]] = []
        default_note = note or END_REASON_LABELS_VI.get(reason, "Hệ thống đã dừng tính giờ")

        with self._lock, get_session(self.session_factory) as db:
            rows = list(
                db.scalars(
                    select(ParkingSession).where(
                        ParkingSession.status.in_(["parked", "paused"])
                    )
                )
            )
            for row in rows:
                stop_dt = (
                    ensure_utc(row.paused_at)
                    if (at_paused_time and row.status == "paused" and row.paused_at is not None)
                    else now_dt
                )
                dur = _net_held_seconds(row.arrived_at, stop_dt, row.paused_seconds)
                row.status = "completed"
                row.left_at = stop_dt
                row.last_seen_at = stop_dt
                row.paused_at = None
                row.duration_seconds = dur
                row.end_reason = reason
                row.note = default_note

                db.add(
                    ParkingEvent(
                        session_id=row.id,
                        event_type="system_shutdown" if reason == "system_shutdown" else "left",
                        slot=row.slot,
                        message=(
                            f"[{row.session_code}] Dừng tính giờ Ô {row.slot} ({default_note}) — "
                            f"Giữ chỗ {format_duration_vi(dur)}"
                        ),
                        occurred_at=stop_dt,
                    )
                )
                closed_items.append(self._serialize_session(row, stop_dt))
        return closed_items

    def heartbeat_active(self, now: Optional[datetime] = None) -> int:
        """Update `last_seen_at` on actively parked rows so hard crashes lose minimal accuracy."""
        now_dt = ensure_utc(now or utc_now())
        with self._lock, get_session(self.session_factory) as db:
            rows = list(
                db.scalars(
                    select(ParkingSession).where(ParkingSession.status == "parked")
                )
            )
            for row in rows:
                row.last_seen_at = now_dt
                row.duration_seconds = _net_held_seconds(row.arrived_at, now_dt, row.paused_seconds)
            return len(rows)

    def record_alert_event(self, alert: dict[str, Any]) -> None:
        """Persist real-time alert into `parking_events` table."""
        now_dt = utc_now()
        try:
            with self._lock, get_session(self.session_factory) as db:
                db.add(
                    ParkingEvent(
                        session_id=None,
                        event_type=str(alert.get("type", "alert"))[:32],
                        slot=alert.get("slot"),
                        message=str(alert.get("message", "")),
                        occurred_at=now_dt,
                    )
                )
        except Exception as exc:
            print(f"[DB] Failed to persist alert event: {exc}")

    def get_active_by_slot(self, now: Optional[datetime] = None) -> dict[str, dict[str, Any]]:
        now_dt = ensure_utc(now or utc_now())
        with self._lock, get_session(self.session_factory) as db:
            rows = list(
                db.scalars(
                    select(ParkingSession)
                    .where(ParkingSession.status.in_(["parked", "paused"]))
                    .order_by(desc(ParkingSession.id))
                )
            )
            active: dict[str, dict[str, Any]] = {}
            for row in rows:
                key = str(row.slot)
                if key not in active:
                    active[key] = self._serialize_session(row, now_dt)
            return active

    def list_sessions(self, limit: int = 100, now: Optional[datetime] = None) -> list[dict[str, Any]]:
        now_dt = ensure_utc(now or utc_now())
        with self._lock, get_session(self.session_factory) as db:
            rows = list(
                db.scalars(
                    select(ParkingSession)
                    .order_by(desc(ParkingSession.id))
                    .limit(int(limit))
                )
            )
            return [self._serialize_session(row, now_dt) for row in rows]

    def get_summary(self, now: Optional[datetime] = None) -> dict[str, Any]:
        sessions = self.list_sessions(limit=5000, now=now)
        total = len(sessions)
        active_count = sum(1 for s in sessions if s["status"] == "parked")
        paused_count = sum(1 for s in sessions if s["status"] == "paused")
        completed = [s for s in sessions if s["status"] == "completed"]
        avg_sec = (
            int(round(sum(s["duration_seconds"] for s in completed) / len(completed)))
            if completed
            else 0
        )

        per_slot: dict[str, dict[str, Any]] = {}
        for slot_num in range(1, 5):
            slot_items = [s for s in sessions if s["slot"] == slot_num]
            total_sec = sum(s["duration_seconds"] for s in slot_items)
            per_slot[str(slot_num)] = {
                "count": len(slot_items),
                "total_seconds": total_sec,
                "total_text": format_duration_vi(total_sec),
            }

        return {
            "total_sessions": total,
            "active_count": active_count,
            "paused_count": paused_count,
            "completed_count": len(completed),
            "avg_duration_seconds": avg_sec,
            "avg_duration_text": format_duration_vi(avg_sec) if completed else "—",
            "per_slot": per_slot,
        }

    def clear_completed(self) -> int:
        """Delete completed sessions while keeping currently parked/paused vehicles intact."""
        with self._lock, get_session(self.session_factory) as db:
            rows = list(
                db.scalars(
                    select(ParkingSession).where(ParkingSession.status == "completed")
                )
            )
            for row in rows:
                db.delete(row)
            return len(rows)

    def export_csv(self) -> str:
        """Export all recorded sessions as UTF-8 BOM CSV (Excel-friendly Vietnamese)."""
        sessions = self.list_sessions(limit=10000)
        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.writer(buf)
        writer.writerow([
            "Ma ID",
            "O do",
            "Trang thai",
            "Thoi gian den",
            "Thoi gian roi di",
            "Thoi gian tam dung (giay)",
            "Thoi gian giu cho (giay)",
            "Thoi gian giu cho",
            "Ly do ket thuc",
        ])
        for s in sessions:
            status_vi = (
                "Đang đỗ"
                if s["status"] == "parked"
                else ("Tạm dừng (mất cam)" if s["status"] == "paused" else "Đã rời đi")
            )
            writer.writerow([
                s["id"],
                f"Ô {s['slot']}",
                status_vi,
                s["arrived_at"] or "",
                s["left_at"] or "",
                s["paused_seconds"],
                s["duration_seconds"],
                s["duration_text"],
                s["end_reason_text"] or s["note"],
            ])
        return buf.getvalue()
