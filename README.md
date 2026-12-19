# Smart Parking Vision — IoT Smart Parking Demo

A tabletop smart parking demo featuring **4 parking slots** and toy cars. A smartphone camera monitors the lot, a laptop processes the video to detect slot occupancy, an ESP32 controls 4 indicator LEDs over MQTT, and a real-time web dashboard displays the live video feed, slot statuses, and alerts.

---

## System Architecture

```text
Phone Camera (Iriun / DroidCam)
        │
        ▼
Laptop (Python: OpenCV + Flask) ──► MQTT Broker (HiveMQ) ──► ESP32 ──► 4 LEDs
        │                                  │
        └─── MJPEG Video Stream ───────────┴───► Web Dashboard (Vietnamese UI)
```

---

## Hardware

- **Camera**: Smartphone acting as a webcam (Iriun or DroidCam), mounted on a stand looking down at **45° or steeper**.
- **Processing Unit**: Laptop without a GPU, running all computer vision tasks and the Flask web server.
- **Microcontroller**: ESP32 dev board (tested with ESP32-S3-N16R8; use the `COM`/`UART` USB-C port because `GPIO 19` shares native `USB D-`), powered via USB (laptop, wall charger, or power bank).
- **Slot Indicators**: 4 LEDs with 220–330Ω resistors connected to **GPIO 16, 17, 18, 8** (Slots 1–4; `GPIO 8` replaces `GPIO 19` on ESP32-S3-N16R8 to stay on the same header side and avoid native `USB D-`), breadboard, and jumper wires.
- **Parking Lot Model**: Matte dark cardboard divided into 4 equal side-by-side slots, plus toy cars.
- **Perspective Calibration**: 4 printed ArUco markers (`DICT_4X4_50`) with white borders placed outside the slots (ID 0: top-left, ID 1: top-right, ID 2: bottom-right, ID 3: bottom-left).

---

## Key Features

- **Perspective-Corrected Vision**: Automatically detects 4 ArUco markers and warps the lot to a fixed top-down view, with ~1-second debouncing to eliminate flicker.
- **Pluggable Detection Pipeline**:
  - *Phase 1*: Reference image comparison against an empty-lot snapshot (with capture trigger and adjustable thresholds).
  - *Phase 2 (Optional)*: Single-class (`car`) YOLO11n detector behind the same detector interface.
- **MQTT Synchronization**: Uses `broker.hivemq.com`. LED **ON** = free (`1`), LED **OFF** = occupied (`0`). Includes WiFi/MQTT auto-reconnect and ESP32 `online`/`offline` Last Will status.
- **Real-Time Web Dashboard (Vietnamese UI)**:
  - Smooth MJPEG live video with detection overlays (green = free, red = occupied).
  - Visual 4-slot diagram and available slot counter.
  - ESP32 online/offline indicator and MQTT connection state.
  - Real-time alerts (lot full, camera lost, markers missing, car straddling two slots) and an arrival/departure event log.

---

## Quick Start

### 1. Install Python Dependencies

```bash
pip install -r requirements.txt
```

### 2. Database Setup (Local Docker PostgreSQL or Neon Cloud + Alembic)

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

- **Option A — Local PostgreSQL via Docker Compose (default when `DATABASE_URL` is unset)**:
  ```bash
  docker compose up -d db
  alembic upgrade head
  ```
  *(Or run both DB and migration container together: `docker compose up -d db && docker compose run --rm migrate`)*
- **Option B — Neon Cloud PostgreSQL**:
  Uncomment `DATABASE_URL` in `.env` and paste your **direct** (non `-pooler`) Neon connection string (`postgresql://...?sslmode=require&channel_binding=require`), then run:
  ```bash
  alembic upgrade head
  ```
- **Offline fallback**: If neither Docker Postgres nor Neon is reachable, the app automatically falls back to a local SQLite file (`data/smart_parking_fallback.db`) when `AUTO_SQLITE_FALLBACK=true`.

### 3. Flash ESP32 Firmware

1. Open [firmware/step1_blink_4leds/step1_blink_4leds.ino](firmware/step1_blink_4leds/step1_blink_4leds.ino) in Arduino IDE to verify your 4 LEDs on `GPIO 16, 17, 18, 8`.
2. Install the **PubSubClient** library, copy `firmware/esp32_parking/secrets.h.example` to `firmware/esp32_parking/secrets.h` and fill in your **2.4 GHz WiFi** credentials, open [firmware/esp32_parking/esp32_parking.ino](firmware/esp32_parking/esp32_parking.ino) (keeping `TOPIC_PREFIX` identical to `config/config.json`), and upload.
3. Test MQTT LED control:
   ```bash
   python scripts/test_mqtt_esp32.py
   ```

### 3. Print ArUco Markers & Calibrate Slots

1. Print the 4 markers from `aruco_markers/` (or regenerate via `python scripts/generate_aruco.py`) and glue them to the 4 outer corners of your dark cardboard lot.
2. Verify phone camera feed:
   ```bash
   python scripts/test_camera.py --scan
   python scripts/test_camera.py 1
   ```
3. Verify ArUco top-down warp and draw the 4 slot rectangles visually:
   ```bash
   python scripts/test_aruco_warp.py 1
   ```
   Press `c` to drag-draw Slots 1–4, `s` to save to `config/config.json`, `r` to capture the empty-lot reference image.

### 4. Run the Full System & Web Dashboard

```bash
python src/main.py --camera 1
```

Open `http://127.0.0.1:5000` in your browser.

### 5. Run Automated Unit Tests

```bash
python -m unittest discover -s tests -v
```

---

## Build Order

1. ESP32 blinks the 4 LEDs (`firmware/step1_blink_4leds/`).
2. ESP32 receives `1010` over MQTT and sets the LEDs (`firmware/esp32_parking/`, `scripts/test_mqtt_esp32.py`).
3. Phone camera feed appears in OpenCV (`src/vision/camera.py`, `scripts/test_camera.py`).
4. ArUco marker detection and top-down perspective warping (`src/vision/warp.py`, `scripts/test_aruco_warp.py`).
5. Slot occupancy detection via reference comparison, publishing to MQTT (`src/vision/ref_detector.py`, `src/mqtt_client.py`, `scripts/test_detection_mqtt.py`).
6. Web dashboard with live MJPEG video and slot/device status (`src/web/`, `src/main.py`).
7. Real-time alerts and event log (`src/vision/state_manager.py`, `src/web/static/app.js`).
8. *(Optional)* YOLO11n detector integration (`src/vision/yolo_detector.py`, `scripts/collect_yolo_frames.py`).

---

## Full Specification

See [Agent.md](Agent.md) for the complete technical specification, wiring guide, MQTT protocol, and acceptance criteria.
