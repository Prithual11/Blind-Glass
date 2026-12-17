# Blind-Glass (`evo11`) — Smart Glasses for the Visually Impaired

An end-to-end assistive smart-glasses project powered by a **single ESP32-CAM (AI-Thinker)**, **Gemini Vision**, **haptic left/right vibration feedback**, **Spotify / Song Mode**, and the **`evo11` companion app**.

---

## Project Structure

```text
blind-glasses/
├── app/                         # evo11 Companion Web / PWA App
│   ├── evo11_app.py             # Backend server (MJPEG, SSE, Vision, Haptics, Spotify)
│   └── static/                  # Mobile & Desktop PWA frontend
├── firmware/
│   └── glasses_cam/
│       └── glasses_cam.ino      # Single ESP32-CAM Arduino sketch (/stream + /vibrate)
├── python/
│   ├── blind_glasses_vision.py  # Standalone OpenCV + streaming CLI app
│   ├── assistant.py             # Simple async vision script
│   ├── smart_guide.py           # Structured navigation script
│   ├── live_test.py             # Gemini Live API test script
│   ├── requirements.txt
│   └── .env.example
├── cad/
│   └── blind_glasses.scad       # Parametric 3D-printable frame & 60x40x16mm pods
└── Launch_evo11.command         # macOS double-click app launcher
```

---

## Quick Start (`evo11` App)

```bash
cd python
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Add your Google AI Studio GEMINI_API_KEY
cd ..
python/.venv/bin/python app/evo11_app.py
```

Then open **http://127.0.0.1:8080** (or double-click `Launch_evo11.command` on macOS).

### `evo11` App Features
- **Camera Switching:** ESP32-CAM (`192.168.4.1:81/stream`), Mac Webcam, or Phone Browser Camera.
- **Fast Streaming Vision + Object Detection:** Bounding boxes, concise `"What I See"` text, and left/right avoidance (`Go left`, `Go right`, `Stop`).
- **Quick Assist:** `Read Text (OCR)` and `Find Item...` (e.g., find a pen, keys, or bottle).
- **Haptic Motors:** Live Left/Right status + `Buzz Left`, `Buzz Both`, `Buzz Right` test buttons (`GPIO 13` / `GPIO 14`).
- **Song Mode & Spotify Integration:** Stays quiet for normal objects while music plays, ducks Spotify volume during short obstacle alerts, and restores volume automatically.

---

## Hardware Architecture (Single ESP32-CAM)

```text
[ESP32-CAM (OV2640)] -- Wi-Fi AP (192.168.4.1) --> [evo11 App (Phone / Laptop)]
       ^                                                    |
       |  HTTP GET /vibrate?side=left|right&ms=300          | Gemini Vision API
       +----------------------------------------------------+
       |                                                    |
  GPIO 13 / 14                                        Bluetooth Audio
       v                                                    v
[Left & Right Coin Motors]                        [BT 5.0 Amp + Speaker]
```

**Why 1 ESP32-CAM is enough:**
Because the microSD card slot is unused, **GPIO 13** and **GPIO 14** directly drive the left and right `2N2222` motor transistors—eliminating the second ESP32 DevKit V1.

---

## Single-Board Component List (BOM)

| No. | Component | Qty | Notes |
| --- | --- | --- | --- |
| 1 | **ESP32-CAM (AI-Thinker, OV2640)** | 1 | Camera + Wi-Fi AP (`BlindGlasses_AP`) + motor controller |
| 2 | **ESP32-CAM-MB USB Base** | 1 | USB programmer for flashing |
| 3 | **Bluetooth 5.0 Audio Module w/ 3W Amp (5V)** | 1 | Pairs with phone/laptop for audio & songs |
| 4 | **8-Ohm Speaker (20–28 mm)** | 1 | Audio output |
| 5 | **10 mm Coin Vibration Motors** | 2 | Left and right directional feedback |
| 6 | **2N2222 NPN Transistors** | 2 | Switches motor current safely |
| 7 | **1N4148 Switching Diodes** | 2 | Flyback protection across each motor |
| 8 | **1 kΩ Resistors** | 2 | Base current-limiting resistors |
| 9 | **470 µF Electrolytic Capacitor (10V or 16V)** | 1 | Across ESP32-CAM `5V` and `GND` to prevent brownouts |
| 10 | **3.7V LiPo Battery (1500–2000 mAh)** | 1 | Main power source |
| 11 | **TP4056 LiPo Charging Board (with protection)** | 1 | USB charging |
| 12 | **MT3608 Boost Converter** | 1 | Set to **5.00 V** with multimeter BEFORE connecting ESP32-CAM |
| 13 | **SPST Slide Switch** | 1 | Main power on/off |
| 14 | **M2 Screws (10–12 mm)** | 4+ | Hinges & pod lids |
| 15 | **28–30 AWG Wire + Heat Shrink** | — | Internal routing |

---

## Pinout & Wiring

### 1. Power Rail (Calibrate First!)
1. **LiPo Battery** → **TP4056** (`B+` / `B-`).
2. **TP4056** (`OUT+` / `OUT-`) → **SPST Slide Switch** → **MT3608** (`IN+` / `IN-`).
3. Measure `OUT+` / `OUT-` on the **MT3608** with a multimeter and adjust the potentiometer to **exactly 5.00 V** before connecting the ESP32-CAM.
4. Connect `5.0V` to **ESP32-CAM** `5V`/`GND` (with the **470 µF capacitor** across `5V` and `GND`, matching polarity) and the **Bluetooth 5.0 Audio Module**.

### 2. Motor Drivers (`GPIO 13` = Left, `GPIO 14` = Right)
> **Note:** **GPIO 13** and **GPIO 14** avoid the `GPIO 12` boot-strapping pin (MTDI) issue on the AI-Thinker ESP32-CAM.

For each motor:
- `ESP32 GPIO (13 or 14)` → `1 kΩ Resistor` → `2N2222 Base (middle pin)`
- `2N2222 Emitter` → `GND`
- `2N2222 Collector` → `Motor (-)`
- `Motor (+)` → `5V`
- `1N4148 Diode` across the motor (stripe/cathode to `5V`, anode to `2N2222 Collector`)

---

## Flashing Firmware & 3D Printing
- **Firmware:** Open `firmware/glasses_cam/glasses_cam.ino` in Arduino IDE, select `AI Thinker ESP32-CAM` (`Huge APP 3MB No OTA`), and upload via `ESP32-CAM-MB`.
- **3D Frame:** Open `cad/blind_glasses.scad` in OpenSCAD. Set `part` to `"assembled"`, `"front"`, `"left_arm"`, `"right_arm"`, `"pod_lid"`, or `"camera_lid"` to export STLs.
# Blind-Glass
