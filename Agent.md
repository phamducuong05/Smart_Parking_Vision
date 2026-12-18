# Agent.md — Smart Parking Demo Technical Specification

This document is the detailed specification for a coding agent building the **Smart Parking Vision** IoT project.

---

## 1. Goal & Working Principles

- **Goal**: Build a tabletop smart parking demo with a 4-slot cardboard lot and toy cars. A phone camera watches the lot, a laptop detects which slots are occupied, an ESP32 controls one LED per slot over MQTT, and a web dashboard displays the live video, slot status, and alerts.
- **Developer Profile**: The developer is a **beginner in hardware**.
- **Agent Guidelines**:
  - Explain all wiring, resistor placement, power setup, and installation steps clearly and patiently.
  - Keep the codebase simple, modular, and easy to read.
  - Follow the **Build Order (Section 8)** strictly: finish and verify each step before moving on to the next.

---

## 2. Hardware & Wiring Guide

### 2.1. Bill of Materials

| Component | Specification |
| :--- | :--- |
| **Camera** | Smartphone running **Iriun** or **DroidCam** as a webcam, mounted on a stand looking down at **45° or steeper**. |
| **Laptop** | Standard laptop **without a GPU**, running all image processing (Python/OpenCV) and the web server (Flask). |
| **ESP32** | ESP32 dev board powered via USB (laptop during flashing, wall charger or power bank during standalone demo). |
| **LED Circuit** | 4 LEDs, 4 × **220–330Ω** resistors, breadboard, and jumper wires. |
| **Parking Lot** | Cardboard with a **matte dark surface**, divided into **4 equal side-by-side slots**, plus toy cars. |
| **ArUco Markers** | 4 printed markers from **`DICT_4X4_50`** with **white borders**, placed outside the parking slots. |

### 2.2. ESP32 GPIO Pinout

| Parking Slot | ESP32 Pin | LED Behavior |
| :--- | :--- | :--- |
| Slot 1 | `GPIO 16` | ON = Free, OFF = Occupied |
| Slot 2 | `GPIO 17` | ON = Free, OFF = Occupied |
| Slot 3 | `GPIO 18` | ON = Free, OFF = Occupied |
| Slot 4 | `GPIO 19` | ON = Free, OFF = Occupied |

**Beginner-Safe Wiring Per LED:**
```text
ESP32 GPIO (16/17/18/19) ──► 220–330Ω Resistor ──► LED Long Leg (Anode +) ──► LED Short Leg (Cathode -) ──► ESP32 GND
```
> **Note**: Always wire a 220–330Ω current-limiting resistor in series with each LED to protect both the LED and the ESP32 GPIO pin. Connect all 4 LED cathodes (`-`) to the breadboard negative rail and wire that rail to an ESP32 `GND` pin.

### 2.3. ArUco Marker Layout (`DICT_4X4_50`)

```text
[ ID 0: Top-Left ] ------------------------ [ ID 1: Top-Right ]
        │                                            │
        │  [ Slot 1 ] [ Slot 2 ] [ Slot 3 ] [ Slot 4 ] │
        │                                            │
[ ID 3: Bottom-Left ] --------------------- [ ID 2: Bottom-Right ]
```
- Place all 4 markers **outside** the 4 slots so toy cars do not occlude them.
- Keep crisp white borders around each printed marker for reliable OpenCV detection.

---

## 3. System Architecture

```text
Phone camera ──► Laptop (Python: OpenCV + Detector + Flask) ──► MQTT Broker (HiveMQ) ──► ESP32 ──► 4 LEDs
                        │                                               │
                        └─────────── MJPEG Video Stream ────────────────┴──────► Web Dashboard (Browser)
```

### Recommended Project Structure

```text
Smart_Parking_Vision/
├── README.md
├── Agent.md
├── config/
│   └── config.json            # Camera source, MQTT prefix, warped slot rects, thresholds
├── firmware/
│   └── esp32_parking/
│       └── esp32_parking.ino  # Arduino firmware for ESP32
├── src/
│   ├── main.py                # Application entry point (vision worker + Flask app)
│   ├── vision/
│   │   ├── camera.py          # OpenCV capture supporting index or stream URL + reconnect
│   │   ├── warp.py            # ArUco DICT_4X4_50 detection & top-down perspective warp
│   │   ├── detector_base.py   # Common detector interface for Phase 1 & Phase 2
│   │   ├── ref_detector.py    # Phase 1: Empty-lot reference image comparison
│   │   ├── yolo_detector.py   # Phase 2 (optional): YOLO11n single-class ('car') detector
│   │   └── state_manager.py   # ~1s debounce, straddling detection, alert generation
│   ├── mqtt_client.py         # Publishes slot states & alerts to HiveMQ
│   └── web/
│       ├── app.py             # Flask server, MJPEG stream, reference capture & config APIs
│       ├── templates/
│       │   └── index.html     # Web Dashboard UI (in Vietnamese)
│       └── static/
│           ├── style.css
│           └── app.js         # MQTT over WSS client, lot diagram, alerts, event log
├── scripts/
│   └── generate_aruco.py      # Utility to generate printable ArUco IDs 0–3 with white borders
├── data/
│   └── reference.jpg          # Saved empty-lot reference image
└── requirements.txt
```

---

## 4. Vision Pipeline

1. **Frame Capture**:
   - Read frames using OpenCV (`cv2.VideoCapture`).
   - Camera source must be configurable as either a **camera index** (e.g., `0`, `1`) or a **stream URL** (e.g., `http://<phone-ip>:4747/video`).
   - Handle camera disconnection gracefully by raising a `camera_lost` alert and retrying connection.

2. **ArUco Detection & Perspective Warping**:
   - Detect the 4 `DICT_4X4_50` markers (`ID 0, 1, 2, 3`).
   - Compute the **center point** of each marker and use the 4 centers to warp the lot into a fixed-size top-down image (`cv2.getPerspectiveTransform` + `cv2.warpPerspective`, e.g., `800 x 400` px).

3. **Slot Configuration**:
   - Define the 4 slot rectangles `[x, y, w, h]` in a config file using **warped-image coordinates**.

4. **Phase 1 — Reference Comparison**:
   - Compare each slot region against a saved reference image of the empty lot (`reference.jpg`).
   - Provide a **keyboard shortcut** (in OpenCV preview) and/or a **UI button** (on the dashboard) to capture/update the empty-lot reference image.
   - Make detection thresholds adjustable (via config and/or UI).

5. **Phase 2 (Optional) — YOLO11n Detector**:
   - Replace the reference comparison with `YOLO11n` trained on one class (`car`), running on warped images.
   - **Interface Requirement**: Keep both Phase 1 and Phase 2 detectors behind the exact same Python interface (e.g., `BaseDetector.detect(warped_frame, slot_rects)`) so switching requires only a config change.

6. **Temporal Debouncing**:
   - Change a slot's reported state only after the new state persists continuously for about **1 second**, preventing flicker from hands or lighting changes.

7. **Missing Marker Handling**:
   - If any of the 4 markers is missing, **keep the last known slot state** (do not overwrite with invalid states) and raise a `markers_missing` alert.

8. **CPU Performance (No GPU)**:
   - Decouple video streaming from detection rate so the MJPEG stream stays smooth even when detection runs only a few times per second (e.g., 3–5 FPS).

---

## 5. MQTT Specification

- **Broker**: `broker.hivemq.com` *(public broker, for demo use only)*.
- **Ports**:
  - `1883` (TCP): Python laptop app and ESP32.
  - `wss://broker.hivemq.com:8884/mqtt` (WebSocket TLS): Web dashboard in browser.
- **Topic Prefix**: Use a unique configurable prefix (e.g., `baido_abc123`) to avoid collisions on the public broker.

### Topics

| Topic | Publisher | Retained | Payload Format |
| :--- | :--- | :---: | :--- |
| `<prefix>/slots` | Laptop | **Yes** | 4 characters for Slots 1–4: `'1'` = free, `'0'` = occupied (e.g., `1010`). |
| `<prefix>/status` | ESP32 | **Yes** | `online` or `offline`. Configure `offline` as the retained **Last Will and Testament (LWT)**. |
| `<prefix>/alerts` | Laptop | No | JSON object: `{"type": "...", "slot": 1, "message": "...", "timestamp": "ISO-8601"}` |

### Publish Rules

- The laptop publishes to `<prefix>/slots` **only when slot states change**, plus **once at startup**.
- Standard alert `type` values for `<prefix>/alerts`:
  - `lot_full` — All 4 slots are occupied (`0000`).
  - `camera_lost` — Unable to read frames from the phone camera.
  - `markers_missing` — Fewer than 4 ArUco markers are detected.
  - `car_straddling` — A car is parked across the boundary of two adjacent slots.

---

## 6. ESP32 Firmware Specification

- **Framework & Libraries**: Arduino framework using `WiFi` and `PubSubClient`.
- **WiFi**: Connects to a **2.4 GHz** WiFi network (ESP32 does not support 5 GHz).
- **LED Logic**:
  - `'1'` (free) → LED **ON** (`HIGH`).
  - `'0'` (occupied) → LED **OFF** (`LOW`).
- **Auto-Reconnect**:
  - Automatically reconnect to WiFi and MQTT if either drops.
  - On MQTT connect, register `offline` (retained) as the Last Will on `<prefix>/status`, publish `online` (retained) to `<prefix>/status`, and subscribe to `<prefix>/slots`.
- **Payload Validation**:
  - Ignore any payload that is not exactly 4 characters long or contains characters other than `'0'` and `'1'`.
- **Serial Diagnostics**:
  - Print WiFi status, IP address, MQTT connection status, received payloads, and ignored invalid payloads to Serial at **`115200` baud**.

---

## 7. Web Dashboard Specification

- **Server**: Served by the Python **Flask** application.
- **UI Language**: All interface labels, alerts, and logs must be in **Vietnamese**.
- **Data Transport**:
  - Live video: **MJPEG** stream served from the laptop (`/video_feed`).
  - Slot states, real-time alerts, and ESP32 status: subscribed directly in the browser over **MQTT WebSocket** (`wss://broker.hivemq.com:8884/mqtt`).
- **Required UI Components**:
  1. **Live Video Feed**: Annotated with slot overlays (**green** = free, **red** = occupied), plus a control to capture the empty-lot reference image.
  2. **Parking Lot Diagram**: Visual representation of the 4 slots and a clear counter showing the number of free slots.
  3. **Connection Indicators**: ESP32 `online`/`offline` status and browser MQTT connection state.
  4. **Real-Time Alerts Panel**: Displays alerts for lot full, camera lost, markers not visible, and car straddling two slots.
  5. **Event Log**: Timestamped log recording when each car arrives in and leaves each slot.

---

## 8. Build Order & Verification

> **Rule**: Finish and verify each step completely before starting the next step.

| Step | Task | Verification Criteria |
| :---: | :--- | :--- |
| **1** | **ESP32 blinks the 4 LEDs** | Flash a simple blink sketch for GPIO 16–19. All 4 LEDs blink in order with correct wiring. |
| **2** | **ESP32 receives `1010` over MQTT** | Publish `1010` to `<prefix>/slots`. Slots 1 & 3 LEDs turn ON, Slots 2 & 4 turn OFF; Serial (`115200`) logs status; `<prefix>/status` reports `online` / `offline`. |
| **3** | **Phone video appears in OpenCV** | Open Iriun/DroidCam feed via configurable index or URL and verify smooth frame capture. |
| **4** | **ArUco detection and warping** | Detect all 4 `DICT_4X4_50` markers (IDs 0–3) and verify a stable top-down warped image even when moving/rotating the camera. |
| **5** | **Reference-comparison slot detection & MQTT publish** | Capture empty reference, place/remove toy cars, verify ~1s debounce, MQTT publish on change, and ESP32 LEDs updating accordingly. |
| **6** | **Web dashboard with video & status** | Open Flask dashboard in browser; verify smooth MJPEG video, 4-slot diagram, free count, ESP32 status, and MQTT status. |
| **7** | **Alerts & event log** | Trigger all 4 alert types (full lot, lost camera, covered marker, straddling car) and verify real-time alerts plus arrival/departure timestamps. |
| **8** | *(Optional)* **YOLO11n detector** | Swap detector via config to `YOLO11n` using the shared interface and verify accuracy on warped frames. |

---

## 9. Definition of Done

The project is complete when all of the following are verified:

- [ ] Placing or removing a toy car updates both the **ESP32 LED** and the **Web Dashboard** within approximately **2 seconds**.
- [ ] Detection continues working accurately after the **camera is moved or rotated**, as long as all **4 ArUco markers** remain visible.
- [ ] The **ESP32 runs standalone** from a USB charger or power bank with no data connection to the laptop.
