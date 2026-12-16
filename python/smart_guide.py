"""
Smart Blind Glasses - Smart Navigation Guide (Webcam & ESP32-CAM)

Describes:
  1. What is in front of the camera
  2. What is happening in the scene
  3. Exact movement instructions ("go straight", "go left", "go right",
     "go back", "take three steps right", "stop", etc.)

Speaks clearly without overlapping audio, displays a live HUD on the video
window, and triggers left/right/both haptic vibration motors.

Usage:
  .venv/bin/python smart_guide.py           # Test with Mac webcam
  .venv/bin/python smart_guide.py --esp32   # Run with ESP32-CAM stream
"""

import argparse
import asyncio
import os
import platform
import subprocess
import time
from typing import Literal

import cv2
import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

load_dotenv()

GUIDE_SYSTEM_PROMPT = """
You are an expert, calm real-time mobility guide for a blind person wearing smart glasses.
Look closely at the camera image and tell the user:
1. WHAT is in front of them (objects, furniture, walls, stairs, doors, people).
2. WHAT is happening (e.g., "a person is walking toward you", "the doorway is open", "path is clear").
3. EXACTLY WHAT TO DO next using clear, practical movement commands such as:
   - "Go straight"
   - "Take two steps left" / "Go left"
   - "Take three steps right" / "Go right"
   - "Stop"
   - "Go back"

Respond ONLY in JSON matching the schema:
- whats_ahead: Brief summary of what is in front and what is happening (max 12 words).
- action: Short movement command (e.g. "Go straight", "3 steps right", "Stop", "Go back").
- vibration: "left" if obstacle is on the left, "right" if on the right, "both" if blocked ahead or dangerous, "none" if clear.
- urgent: true if there is an immediate collision risk, stairs, curb, or moving hazard.
- spoken_guide: Natural, clear spoken guidance combining what is in front, what is happening, and what to do (max 20 words). Example: "A chair is blocking the center. Take two steps right, then go straight."
"""


class GuideInstruction(BaseModel):
    whats_ahead: str
    action: str
    vibration: Literal["left", "right", "both", "none"]
    urgent: bool
    spoken_guide: str


class SpeechManager:
    """Speaks instructions cleanly without overlapping audio."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._last_spoken = ""
        self._last_spoken_time = 0.0

    def is_speaking(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def speak(self, text: str, urgent: bool = False) -> None:
        if not text.strip():
            return

        now = time.monotonic()
        # Avoid repeating the exact same sentence within 4 seconds unless urgent
        if text == self._last_spoken and not urgent and (now - self._last_spoken_time) < 4.0:
            return

        # If urgent, interrupt current speech immediately
        if urgent and self.is_speaking() and self._proc is not None:
            self._proc.terminate()
            self._proc = None

        # Wait for normal speech to finish instead of talking over itself
        if self.is_speaking():
            return

        print(f"[VOICE] {text}")
        self._last_spoken = text
        self._last_spoken_time = now

        if platform.system() == "Darwin":
            # -r 195 sets a crisp, clear speaking rate on macOS
            self._proc = subprocess.Popen(["say", "-r", "195", text])
        else:
            try:
                import pyttsx3

                engine = pyttsx3.init()
                engine.say(text)
                engine.runAndWait()
            except Exception as exc:
                print(f"[TTS WARNING] {exc}")


async def trigger_vibration(
    http_client: httpx.AsyncClient,
    esp32_ip: str,
    side: str,
    urgent: bool,
    use_esp32: bool,
) -> str:
    if side == "none":
        return "OFF"

    duration_ms = 450 if urgent else 250
    if not use_esp32:
        print(f"[MOTORS] >>> {side.upper()} ({duration_ms}ms) [SIMULATED] <<<")
        return f"{side.upper()} ({duration_ms}ms)"

    try:
        resp = await http_client.get(
            f"http://{esp32_ip}/vibrate",
            params={"side": side, "ms": duration_ms},
            timeout=1.0,
        )
        print(f"[ESP32 MOTORS] {side.upper()} -> {resp.text}")
        return f"{side.upper()} ({duration_ms}ms)"
    except Exception as exc:
        print(f"[ESP32 ERROR] {exc}")
        return "ESP32 ERR"


def draw_hud(frame, action: str, whats_ahead: str, motor_status: str, urgent: bool):
    """Draw a readable status bar at the bottom of the preview window."""
    h, w = frame.shape[:2]
    bar_h = 85
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, h - bar_h), (w, h), (15, 15, 15), -1)
    cv2.addWeighted(overlay, 0.78, frame, 0.22, 0, frame)

    action_color = (0, 80, 255) if urgent else (0, 230, 120)
    cv2.putText(
        frame,
        f"ACTION: {action.upper()}   |   MOTORS: {motor_status}",
        (14, h - 52),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        action_color,
        2,
    )
    cv2.putText(
        frame,
        f"AHEAD: {whats_ahead[:75]}",
        (14, h - 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (235, 235, 235),
        1,
    )
    return frame


async def run_guide(use_esp32: bool, interval_sec: float, model_name: str) -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("Missing GEMINI_API_KEY in .env or environment.")

    esp32_ip = os.getenv("ESP32_IP", "192.168.4.1")
    source: str | int = f"http://{esp32_ip}:81/stream" if use_esp32 else 0

    # Open camera first so macOS permission prompt is handled cleanly
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(
            f"Could not open camera ({source}). "
            "On macOS, enable Camera for Terminal in System Settings -> Privacy & Security -> Camera."
        )

    client = genai.Client(api_key=api_key)
    speaker = SpeechManager()

    current_action = "Scanning..."
    current_ahead = "Looking at what is in front of you..."
    current_motor = "OFF"
    current_urgent = False
    last_sent = 0.0

    print(f"[INFO] Smart Guide started | Model: {model_name} | Source: {source}")
    print("[INFO] Press 'q' in the video window or Ctrl+C to quit.\n")

    async with httpx.AsyncClient() as http_client:
        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    await asyncio.sleep(0.05)
                    continue

                display = draw_hud(
                    frame.copy(),
                    current_action,
                    current_ahead,
                    current_motor,
                    current_urgent,
                )
                cv2.imshow("BlindGlasses - Smart Guide (Press Q to quit)", display)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

                now = time.monotonic()
                if now - last_sent < interval_sec:
                    await asyncio.sleep(0.02)
                    continue

                last_sent = now
                resized = cv2.resize(frame, (640, 480))
                ok, jpeg = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                if not ok:
                    continue

                try:
                    response = await asyncio.to_thread(
                        client.models.generate_content,
                        model=model_name,
                        contents=[
                            types.Part.from_bytes(
                                data=jpeg.tobytes(),
                                mime_type="image/jpeg",
                            ),
                            "Describe what is in front of me, what is happening, and tell me exactly how to move.",
                        ],
                        config=types.GenerateContentConfig(
                            system_instruction=GUIDE_SYSTEM_PROMPT,
                            response_mime_type="application/json",
                            response_schema=GuideInstruction,
                            temperature=0.2,
                        ),
                    )
                    guide = GuideInstruction.model_validate_json(response.text)

                    current_action = guide.action
                    current_ahead = guide.whats_ahead
                    current_urgent = guide.urgent
                    current_motor = await trigger_vibration(
                        http_client, esp32_ip, guide.vibration, guide.urgent, use_esp32
                    )

                    print(f"[AHEAD] {guide.whats_ahead} | [DO] {guide.action}")
                    speaker.speak(guide.spoken_guide, urgent=guide.urgent)

                except Exception as exc:
                    print(f"[AI ERROR] {exc}")

        except KeyboardInterrupt:
            print("\nStopping Smart Guide...")
        finally:
            cap.release()
            cv2.destroyAllWindows()


def main() -> None:
    parser = argparse.ArgumentParser(description="Smart Blind Glasses Navigation Guide")
    parser.add_argument(
        "--esp32",
        action="store_true",
        help="Use ESP32-CAM stream and real /vibrate endpoint",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=float(os.getenv("FRAME_INTERVAL_SEC", "1.5")),
        help="Seconds between AI vision checks (default: 1.5)",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        help="Gemini model to use",
    )
    args = parser.parse_args()
    asyncio.run(run_guide(args.esp32, args.interval, args.model))


if __name__ == "__main__":
    main()
