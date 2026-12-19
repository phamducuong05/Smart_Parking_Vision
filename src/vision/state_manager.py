"""Temporal debouncing, last-known-state preservation, alerts, and arrival/departure logs."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import Any, Optional

from .session_store import ParkingSessionStore


def iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class StateUpdate:
    slots_payload: str
    slots_changed: bool
    confirmed_occupied: list[bool]
    new_alerts: list[dict[str, Any]] = field(default_factory=list)
    active_alerts: dict[str, dict[str, Any]] = field(default_factory=dict)
    new_events: list[dict[str, Any]] = field(default_factory=list)


class ParkingStateManager:
    """
    Maintains stable slot states with ~1s debounce and generates real-time alerts:
      - lot_full
      - camera_lost
      - markers_missing
      - car_straddling
    """

    def __init__(
        self,
        num_slots: int = 4,
        debounce_seconds: float = 1.0,
        session_store: Optional[ParkingSessionStore] = None,
        camera_lost_policy: str = "pause_and_timeout",
        camera_lost_timeout_seconds: float = 30.0,
    ) -> None:
        self.num_slots = int(num_slots)
        self.debounce_seconds = float(debounce_seconds)
        self.session_store = session_store
        self.camera_lost_policy = str(camera_lost_policy).strip().lower()
        self.camera_lost_timeout_seconds = max(1.0, float(camera_lost_timeout_seconds))

        # Confirmed state: False = free ('1'), True = occupied ('0')
        self.confirmed_occupied: list[bool] = [False] * self.num_slots
        self._pending_state: list[Optional[bool]] = [None] * self.num_slots
        self._pending_since: list[Optional[float]] = [None] * self.num_slots

        # Tracking sustained conditions before raising alerts / camera-lost lifecycle
        self._markers_missing_since: Optional[float] = None
        self._straddle_since: dict[tuple[int, int], float] = {}
        self._camera_lost_since: Optional[float] = None
        self._camera_sessions_paused: bool = False
        self._camera_timeout_closed: bool = False

        # Currently active alerts keyed by alert key (prevents MQTT spam)
        self.active_alerts: dict[str, dict[str, Any]] = {}
        self.event_log: deque[dict[str, Any]] = deque(maxlen=100)
        self.alert_history: deque[dict[str, Any]] = deque(maxlen=50)

    def set_debounce(self, debounce_seconds: float) -> None:
        self.debounce_seconds = max(0.2, min(5.0, float(debounce_seconds)))

    def slots_payload(self) -> str:
        """Return 4-char MQTT payload: '1' = free, '0' = occupied."""
        return "".join("0" if occ else "1" for occ in self.confirmed_occupied)

    def free_count(self) -> int:
        return sum(1 for occ in self.confirmed_occupied if not occ)

    def _reset_slot_pending(self) -> None:
        for i in range(self.num_slots):
            self._pending_state[i] = None
            self._pending_since[i] = None

    def _raise_alert(
        self,
        key: str,
        alert_type: str,
        slot: Optional[int],
        message: str,
        new_alerts: list[dict[str, Any]],
    ) -> None:
        if key in self.active_alerts:
            return
        alert = {
            "type": alert_type,
            "slot": slot,
            "message": message,
            "timestamp": iso_now(),
        }
        self.active_alerts[key] = alert
        self.alert_history.appendleft(alert)
        new_alerts.append(alert)
        if self.session_store is not None:
            self.session_store.record_alert_event(alert)

    def _clear_alert(self, key: str) -> None:
        self.active_alerts.pop(key, None)

    def update(
        self,
        camera_connected: bool,
        all_markers_found: bool,
        missing_markers: list[int],
        raw_occupied: Optional[list[bool]] = None,
        straddling_pairs: Optional[list[tuple[int, int]]] = None,
        detector_ready: bool = True,
        now: Optional[float] = None,
    ) -> StateUpdate:
        ts = time.monotonic() if now is None else now
        new_alerts: list[dict[str, Any]] = []
        new_events: list[dict[str, Any]] = []
        slots_changed = False

        # 1. Camera lost handling (keep last known slot state + apply timer policy)
        if not camera_connected:
            self._reset_slot_pending()
            self._markers_missing_since = None
            self._straddle_since.clear()
            if self._camera_lost_since is None:
                self._camera_lost_since = ts

            self._raise_alert(
                key="camera_lost",
                alert_type="camera_lost",
                slot=None,
                message="Mất tín hiệu từ camera điện thoại!",
                new_alerts=new_alerts,
            )

            if self.session_store is not None:
                if self.camera_lost_policy == "stop_immediately":
                    if not self._camera_timeout_closed:
                        closed = self.session_store.close_all_active(
                            reason="camera_lost_timeout",
                            note="Mất tín hiệu camera — tự dừng tính giờ ngay",
                        )
                        self._camera_timeout_closed = True
                        for item in closed:
                            ev = {
                                "id": item["id"],
                                "slot": item["slot"],
                                "action": "left",
                                "message": f"[{item['id']}] Dừng tính giờ Ô {item['slot']} do mất camera ({item['duration_text']})",
                                "timestamp": iso_now(),
                            }
                            self.event_log.appendleft(ev)
                            new_events.append(ev)
                elif self.camera_lost_policy == "pause_and_timeout":
                    if not self._camera_sessions_paused and not self._camera_timeout_closed:
                        paused = self.session_store.pause_all_active()
                        if paused:
                            self._camera_sessions_paused = True
                    elif (
                        self._camera_sessions_paused
                        and not self._camera_timeout_closed
                        and (ts - self._camera_lost_since) >= self.camera_lost_timeout_seconds
                    ):
                        closed = self.session_store.close_all_active(
                            reason="camera_lost_timeout",
                            note=f"Mất tín hiệu camera quá {int(self.camera_lost_timeout_seconds)} giây — tự dừng tính giờ",
                            at_paused_time=True,
                        )
                        self._camera_sessions_paused = False
                        self._camera_timeout_closed = True
                        for item in closed:
                            ev = {
                                "id": item["id"],
                                "slot": item["slot"],
                                "action": "left",
                                "message": f"[{item['id']}] Tự dừng tính giờ Ô {item['slot']} (mất cam quá {int(self.camera_lost_timeout_seconds)}s) — {item['duration_text']}",
                                "timestamp": iso_now(),
                            }
                            self.event_log.appendleft(ev)
                            new_events.append(ev)

            return StateUpdate(
                slots_payload=self.slots_payload(),
                slots_changed=False,
                confirmed_occupied=list(self.confirmed_occupied),
                new_alerts=new_alerts,
                active_alerts=dict(self.active_alerts),
                new_events=new_events,
            )
        else:
            self._clear_alert("camera_lost")
            self._camera_lost_since = None

        # 2. Missing ArUco markers handling (keep last known state)
        if not all_markers_found:
            self._reset_slot_pending()
            self._straddle_since.clear()
            if self._markers_missing_since is None:
                self._markers_missing_since = ts
            elif (ts - self._markers_missing_since) >= 0.6:
                missing_str = ", ".join(str(m) for m in missing_markers)
                self._raise_alert(
                    key="markers_missing",
                    alert_type="markers_missing",
                    slot=None,
                    message=f"Không nhìn thấy đủ 4 mã ArUco (thiếu ID: {missing_str}). Đang giữ trạng thái gần nhất.",
                    new_alerts=new_alerts,
                )
            return StateUpdate(
                slots_payload=self.slots_payload(),
                slots_changed=False,
                confirmed_occupied=list(self.confirmed_occupied),
                new_alerts=new_alerts,
                active_alerts=dict(self.active_alerts),
                new_events=new_events,
            )
        else:
            self._markers_missing_since = None
            self._clear_alert("markers_missing")

        # 3. Reconcile paused / timed-out sessions once camera & markers are healthy again
        if (
            self.session_store is not None
            and detector_ready
            and raw_occupied is not None
            and len(raw_occupied) == self.num_slots
        ):
            if self._camera_sessions_paused:
                active_map = self.session_store.get_active_by_slot()
                for i in range(self.num_slots):
                    slot_num = i + 1
                    sess = active_map.get(str(slot_num))
                    if sess and sess.get("status") == "paused":
                        if bool(raw_occupied[i]):
                            self.session_store.resume_slot(slot_num)
                        else:
                            ended = self.session_store.end_session(
                                slot_num,
                                reason="camera_lost_left",
                                note="Xe đã rời đi trong lúc mất camera",
                            )
                            self.confirmed_occupied[i] = False
                            slots_changed = True
                            if ended:
                                ev = {
                                    "id": ended["id"],
                                    "slot": slot_num,
                                    "action": "left",
                                    "duration_seconds": ended["duration_seconds"],
                                    "duration_text": ended["duration_text"],
                                    "message": f"[{ended['id']}] Xe rời Ô {slot_num} trong lúc mất cam — Giữ chỗ {ended['duration_text']}",
                                    "timestamp": iso_now(),
                                }
                                self.event_log.appendleft(ev)
                                new_events.append(ev)
                self._camera_sessions_paused = False
            elif self._camera_timeout_closed:
                # Previous sessions were closed during a long camera outage; if a car is still
                # present on recovery, ensure it gets a fresh session when occupied.
                for i in range(self.num_slots):
                    if bool(raw_occupied[i]) and self.confirmed_occupied[i]:
                        self.session_store.start_session(slot=i + 1)
                self._camera_timeout_closed = False

        # 4. Per-slot debouncing (only when detector is ready)
        if detector_ready and raw_occupied is not None and len(raw_occupied) == self.num_slots:
            for i in range(self.num_slots):
                raw_val = bool(raw_occupied[i])
                if raw_val == self.confirmed_occupied[i]:
                    self._pending_state[i] = None
                    self._pending_since[i] = None
                    continue

                if self._pending_state[i] != raw_val:
                    self._pending_state[i] = raw_val
                    self._pending_since[i] = ts
                elif self._pending_since[i] is not None and (ts - self._pending_since[i]) >= self.debounce_seconds:
                    self.confirmed_occupied[i] = raw_val
                    self._pending_state[i] = None
                    self._pending_since[i] = None
                    slots_changed = True

                    action = "arrived" if raw_val else "left"
                    slot_num = i + 1
                    session_id = None
                    duration_seconds = None
                    duration_text = None

                    if self.session_store is not None:
                        if raw_val:
                            sess = self.session_store.start_session(slot=slot_num)
                            session_id = sess["id"]
                        else:
                            sess = self.session_store.end_session(slot=slot_num)
                            if sess is not None:
                                session_id = sess["id"]
                                duration_seconds = sess["duration_seconds"]
                                duration_text = sess["duration_text"]

                    if raw_val:
                        msg = (
                            f"[{session_id}] Xe vào Ô {slot_num}"
                            if session_id
                            else f"Xe vào Ô {slot_num}"
                        )
                    else:
                        if session_id and duration_text:
                            msg = f"[{session_id}] Xe rời Ô {slot_num} — Giữ chỗ {duration_text}"
                        else:
                            msg = f"Xe rời Ô {slot_num}"

                    ev = {
                        "id": session_id,
                        "slot": slot_num,
                        "action": action,
                        "duration_seconds": duration_seconds,
                        "duration_text": duration_text,
                        "message": msg,
                        "timestamp": iso_now(),
                    }
                    self.event_log.appendleft(ev)
                    new_events.append(ev)

        # 4. Lot full alert
        if all(self.confirmed_occupied):
            self._raise_alert(
                key="lot_full",
                alert_type="lot_full",
                slot=None,
                message="Bãi đỗ xe đã hết chỗ trống (0/4 chỗ)!",
                new_alerts=new_alerts,
            )
        else:
            self._clear_alert("lot_full")

        # 5. Car straddling alert (debounced to avoid hand-passing false triggers)
        current_pairs = set(straddling_pairs or [])
        for pair in list(self._straddle_since.keys()):
            if pair not in current_pairs:
                del self._straddle_since[pair]
                self._clear_alert(f"car_straddling_{pair[0]}_{pair[1]}")

        for pair in current_pairs:
            if pair not in self._straddle_since:
                self._straddle_since[pair] = ts
            elif (ts - self._straddle_since[pair]) >= self.debounce_seconds:
                self._raise_alert(
                    key=f"car_straddling_{pair[0]}_{pair[1]}",
                    alert_type="car_straddling",
                    slot=pair[0],
                    message=f"Phát hiện xe đỗ đè lên vạch giữa Ô {pair[0]} và Ô {pair[1]}!",
                    new_alerts=new_alerts,
                )

        return StateUpdate(
            slots_payload=self.slots_payload(),
            slots_changed=slots_changed,
            confirmed_occupied=list(self.confirmed_occupied),
            new_alerts=new_alerts,
            active_alerts=dict(self.active_alerts),
            new_events=new_events,
        )
