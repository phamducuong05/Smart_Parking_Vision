"""
Step 2: Test ESP32 MQTT LED control and online/offline status.

Usage:
    python scripts/test_mqtt_esp32.py          # Interactive mode
    python scripts/test_mqtt_esp32.py 1010     # Publish '1010' once (retained) and exit
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import paho.mqtt.client as mqtt
from src.config import load_config


def make_client() -> mqtt.Client:
    if hasattr(mqtt, "CallbackAPIVersion"):
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    return mqtt.Client()


def main():
    cfg = load_config()
    broker = cfg["mqtt"]["broker"]
    port = int(cfg["mqtt"]["port"])
    prefix = cfg["mqtt"]["prefix"]
    topic_slots = f"{prefix}/slots"
    topic_status = f"{prefix}/status"

    client = make_client()

    def on_connect(c, userdata, flags, reason_code, properties=None):
        print(f"[MQTT] Connected to {broker}:{port} (rc={reason_code})")
        c.subscribe(topic_status, qos=1)
        c.subscribe(topic_slots, qos=1)

    def on_message(c, userdata, msg):
        payload = msg.payload.decode("utf-8", errors="replace")
        print(f"[RECV] {msg.topic} -> {payload!r}")

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(broker, port, keepalive=30)
    client.loop_start()
    time.sleep(1.0)

    try:
        if len(sys.argv) > 1:
            payload = sys.argv[1].strip()
            print(f"[SEND] {topic_slots} -> {payload!r} (retained=True)")
            client.publish(topic_slots, payload, qos=1, retain=True).wait_for_publish()
            time.sleep(1.0)
            return

        print("================================================")
        print(f"MQTT Prefix : {prefix}")
        print(f"Slots topic : {topic_slots}")
        print(f"Status topic: {topic_status}")
        print("Enter a 4-char state (e.g. 1010, 1111, 0000),")
        print("or 'demo' to cycle patterns, or 'q' to quit.")
        print("================================================")

        while True:
            cmd = input("Payload > ").strip()
            if cmd.lower() in ("q", "quit", "exit"):
                break
            if cmd.lower() == "demo":
                for pattern in ("1000", "0100", "0010", "0001", "1010", "0101", "1111", "0000"):
                    print(f"[SEND] {pattern}")
                    client.publish(topic_slots, pattern, qos=1, retain=True)
                    time.sleep(1.2)
                continue
            if not cmd:
                continue
            client.publish(topic_slots, cmd, qos=1, retain=True)
            print(f"[SEND] {topic_slots} -> {cmd!r}")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
