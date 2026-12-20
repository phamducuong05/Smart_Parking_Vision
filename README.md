# Smart Parking Vision — IoT Smart Parking Demo

A tabletop smart parking demo featuring **4 parking slots** and toy cars. A smartphone camera monitors the lot, a laptop processes the video to detect slot occupancy, an ESP32 controls 4 indicator LEDs over MQTT, PostgreSQL/Neon persists parking sessions by vehicle ID, and a real-time web dashboard displays the live video feed, slot statuses, alerts, and session history.

---

## System Architecture

```text
Phone Camera (Iriun / DroidCam)
        │
        ▼
Laptop (Python: OpenCV + YOLO11n + Flask) ──► MQTT Broker (HiveMQ) ──► ESP32 ──► 4 LEDs
        │                  │                          │
        │                  ▼                          │
        │        PostgreSQL (Docker / Neon)           │
        └─── MJPEG Video Stream ──────────────────────┴───► Web Dashboard (Vietnamese UI)
```

---

## Hardware

- **Camera**: Smartphone acting as a webcam (Iriun or DroidCam), mounted on a stand looking down at **45° or steeper**.
- **Processing Unit**: Laptop without a GPU, running all computer vision tasks and the Flask web server.
- **Microcontroller**: ESP32 dev board (tested with ESP32-S3-N16R8; use the `COM`/`UART` USB-C port), powered via USB (laptop, wall charger, or power bank).
- **Slot Indicators**: 4 LEDs with 220–330Ω resistors connected to **GPIO 16, 17, 18, 8** (Slots 1–4; `GPIO 8` replaces `GPIO 19` on ESP32-S3-N16R8 to keep all 4 pins adjacent and avoid native `USB D-`), breadboard, and jumper wires.
- **Parking Lot Model**: Matte cardboard divided into 4 equal side-by-side slots, plus toy cars.
- **Perspective Calibration**: 4 printed ArUco markers (`DICT_4X4_50`) with white borders placed outside the slots (ID 0: top-left, ID 1: top-right, ID 2: bottom-right, ID 3: bottom-left).

---

## Key Features

- **Perspective-Corrected Vision**: Automatically detects 4 ArUco markers and warps the lot to a fixed `800×400` top-down view, with ~1-second debouncing to eliminate flicker.
- **Pluggable Detection Pipeline (`BaseDetector`)**:
  - *Reference Comparison*: Fast empty-lot pixel differencing with adjustable thresholds.
  - *YOLO11n Object Detection*: Runs a fine-tuned single-class (`car`) or COCO pretrained YOLO11n model on warped frames with live bounding boxes and hot-switching on the dashboard.
- **MQTT Synchronization**: Uses `broker.hivemq.com`. LED **ON** = free (`1`), LED **OFF** = occupied (`0`). Includes WiFi/MQTT auto-reconnect and ESP32 `online`/`offline` Last Will status.
- **Session Persistence & Lifecycle (PostgreSQL / Neon + Alembic)**:
  - Assigns sequential vehicle stay IDs (`XE-0001`, `XE-0002`, ...) and tracks arrival time, departure time, and hold duration.
  - Automatically freezes active timers on graceful shutdown (`Ctrl+C`) and recovers orphaned sessions via heartbeat on crash.
  - Pauses active timers on camera loss and auto-closes after a configurable timeout (default `30s`).
  - Exports session history to Excel-compatible UTF-8 CSV.
- **Real-Time Web Dashboard (Vietnamese UI)**:
  - Smooth MJPEG live video with slot overlays and YOLO11n bounding boxes.
  - Architectural 4-slot lot diagram, free slot counter, live per-slot signal meters, and hold timers.
  - Unified ESP32, MQTT, Camera, ArUco, and Database status strip.
  - Real-time alerts (`lot_full`, `camera_lost`, `markers_missing`, `car_straddling`), event log, and filterable session table.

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

- **Local PostgreSQL via Docker Compose** (default when `DATABASE_URL` is unset):
  ```bash
  docker compose up -d db
  python -m alembic upgrade head
  ```
- **Neon Cloud PostgreSQL**:
  Uncomment `DATABASE_URL` in `.env` and paste your direct (non `-pooler`) Neon connection string, then run:
  ```bash
  python -m alembic upgrade head
  ```
- **Offline Fallback**: If neither Docker Postgres nor Neon is reachable and `AUTO_SQLITE_FALLBACK=true`, the app falls back to `data/smart_parking_fallback.db`.

### 3. Flash ESP32 Firmware

1. Open `firmware/step1_blink_4leds/step1_blink_4leds.ino` in Arduino IDE to verify your 4 LEDs on `GPIO 16, 17, 18, 8`.
2. Install the **PubSubClient** library, copy `firmware/esp32_parking/secrets.h.example` to `firmware/esp32_parking/secrets.h` with your **2.4 GHz WiFi** credentials, open `firmware/esp32_parking/esp32_parking.ino` (keeping `TOPIC_PREFIX` aligned with `config/config.json`), and upload.
3. Verify MQTT LED control:
   ```bash
   python scripts/test_mqtt_esp32.py
   ```

### 4. Print ArUco Markers & Calibrate Slots

1. Print the 4 markers from `aruco_markers/` (or regenerate via `python scripts/generate_aruco.py`) and mount them on the 4 outer corners of the lot.
2. Verify phone camera feed:
   ```bash
   python scripts/test_camera.py --scan
   python scripts/test_camera.py 0
   ```
3. Verify ArUco top-down warp and draw the 4 slot rectangles visually:
   ```bash
   python scripts/test_aruco_warp.py 0
   ```
   Press `c` to drag-draw Slots 1–4, `s` to save to `config/config.json`, `r` to capture `data/reference.jpg`.

### 5. YOLO11n Setup & Fine-Tuning

- Download base weights (if not using a custom trained file):
  ```bash
  python scripts/download_yolo.py
  ```
- Collect warped `800×400` training frames (include cars + hard-negative non-car objects):
  ```bash
  python scripts/collect_yolo_frames.py 0
  ```
- Fine-tune on Google Colab using `notebooks/train_yolo11n_colab.ipynb` and place the exported weights at `models/yolo11n_pretrained_ver2.pt` (matching `detector.yolo_model` in `config/config.json`).

### 6. Run the System & Web Dashboard

```bash
python src/main.py
# Or explicitly select a detector:
python src/main.py --detector yolo
python src/main.py --detector reference
```

Open `http://127.0.0.1:5000` in your browser.

### 7. Run Automated Unit Tests

```bash
python -m unittest discover -s tests -v
```

---

## Build Order

1. ESP32 blinks the 4 LEDs (`firmware/step1_blink_4leds/`).
2. ESP32 receives `1010` over MQTT and sets the LEDs (`firmware/esp32_parking/`, `scripts/test_mqtt_esp32.py`).
3. Phone camera feed appears in OpenCV (`src/vision/camera.py`, `scripts/test_camera.py`).
4. ArUco marker detection and top-down perspective warping (`src/vision/warp.py`, `scripts/test_aruco_warp.py`).
5. Slot occupancy detection via reference comparison and MQTT publishing (`src/vision/ref_detector.py`, `src/mqtt_client.py`, `scripts/test_detection_mqtt.py`).
6. Web dashboard with live MJPEG video and slot/device status (`src/web/`, `src/main.py`).
7. Real-time alerts, event log, and PostgreSQL/Neon session tracking (`src/vision/state_manager.py`, `src/vision/session_store.py`, `src/web/static/app.js`).
8. Fine-tuned YOLO11n detector (`src/vision/yolo_detector.py`, `notebooks/train_yolo11n_colab.ipynb`).

---

## Full Specification

See [Agent.md](Agent.md) for the complete technical specification, wiring guide, MQTT protocol, and acceptance criteria.
