"""MQTT client for publishing slot states/alerts and observing ESP32 online/offline status."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any, Optional

import paho.mqtt.client as mqtt


class ParkingMqttClient:
    """Thin, auto-reconnecting MQTT wrapper around paho-mqtt."""

    def __init__(
        self,
        broker: str = "broker.hivemq.com",
        port: int = 1883,
        prefix: str = "baido_spv_8842",
    ) -> None:
        self.broker = broker
        self.port = int(port)
        self.prefix = prefix.strip("/")

        self.topic_slots = f"{self.prefix}/slots"
        self.topic_status = f"{self.prefix}/status"
        self.topic_alerts = f"{self.prefix}/alerts"

        self._lock = threading.Lock()
        self._connected = False
        self._esp32_status = "offline"
        self._initial_slots_to_publish: Optional[str] = None
        self._startup_published = False

        client_id = f"smart_parking_laptop_{uuid.uuid4().hex[:8]}"
        if hasattr(mqtt, "CallbackAPIVersion"):
            self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        else:
            self._client = mqtt.Client(client_id=client_id)

        self._client.reconnect_delay_set(min_delay=1, max_delay=10)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def esp32_status(self) -> str:
        with self._lock:
            return self._esp32_status

    def start(self, initial_slots: Optional[str] = None) -> None:
        with self._lock:
            self._initial_slots_to_publish = initial_slots
            self._startup_published = False
        try:
            self._client.connect_async(self.broker, self.port, keepalive=30)
            self._client.loop_start()
        except Exception as exc:
            print(f"[MQTT] Failed to start connection: {exc}")

    def stop(self) -> None:
        try:
            self._client.loop_stop()
            self._client.disconnect()
        except Exception:
            pass
        with self._lock:
            self._connected = False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        rc = getattr(reason_code, "value", reason_code)
        ok = (rc == 0)
        with self._lock:
            self._connected = ok
            should_publish_startup = ok and (not self._startup_published) and (self._initial_slots_to_publish is not None)
            startup_payload = self._initial_slots_to_publish
            if should_publish_startup:
                self._startup_published = True

        if ok:
            print(f"[MQTT] Connected to {self.broker}:{self.port} (prefix={self.prefix})")
            client.subscribe(self.topic_status, qos=1)
            if should_publish_startup and startup_payload is not None:
                self.publish_slots(startup_payload)
        else:
            print(f"[MQTT] Connect failed with code={reason_code}")

    def _on_disconnect(self, client, userdata, *args, **kwargs) -> None:
        with self._lock:
            self._connected = False
        print("[MQTT] Disconnected from broker. Auto-reconnecting...")

    def _on_message(self, client, userdata, msg) -> None:
        if msg.topic == self.topic_status:
            payload = msg.payload.decode("utf-8", errors="replace").strip().lower()
            if payload in ("online", "offline"):
                with self._lock:
                    self._esp32_status = payload
                print(f"[MQTT] ESP32 status -> {payload}")

    def publish_slots(self, payload: str) -> bool:
        """Publish retained 4-character slot state ('1'=free, '0'=occupied)."""
        if len(payload) != 4 or any(c not in "01" for c in payload):
            return False
        info = self._client.publish(self.topic_slots, payload, qos=1, retain=True)
        print(f"[MQTT] Published slots -> {self.topic_slots}: '{payload}'")
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def publish_alert(self, alert: dict[str, Any]) -> bool:
        """Publish JSON alert payload: {type, slot, message, timestamp}."""
        body = json.dumps(
            {
                "type": alert.get("type", "unknown"),
                "slot": alert.get("slot"),
                "message": alert.get("message", ""),
                "timestamp": alert.get("timestamp", ""),
            },
            ensure_ascii=False,
        )
        info = self._client.publish(self.topic_alerts, body, qos=0, retain=False)
        print(f"[MQTT] Published alert -> {self.topic_alerts}: {body}")
        return info.rc == mqtt.MQTT_ERR_SUCCESS
