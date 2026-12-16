"""
Smart Blind Glasses - Python Vision & Haptic Assistant

Captures frames from the ESP32-CAM stream (or local webcam with --webcam),
sends them to Gemini at a rate-limit-safe interval, speaks concise navigation
guidance aloud, and triggers left/right vibration motors on the ESP32-CAM.

Usage:
  1. Copy .env.example to .env and set GEMINI_API_KEY.
  2. Test with laptop webcam:
       python assistant.py --webcam
  3. Run with BlindGlasses_AP Wi-Fi connected:
       python assistant.py
"""

import argparse
import asyncio
import json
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

SYSTEM_PROMPT = """
You are a real-time navigation assistant for a blind person wearing smart glasses.
Analyze the camera image and identify immediate obstacles, hazards, stairs, doors,
or people in their walking path.

Respond ONLY with JSON matching the schema:
- side: "left" if obstacle is on the left (user should steer right),
        "right" if obstacle is on the right (user should steer left),
        "both" if obstacle is directly ahead / blocking path,
        "none" if path is clear.
- urgent: true if an obstacle is very close (< 1.5 meters) or dangerous (stairs/curb/vehicle).
- speech: A very short, calm spoken instruction (max 10 words), e.g.
          "Chair on your left, step slightly right."
          or "" (empty string) if path is clear and nothing new needs to be said.
"""


class NavigationCue(BaseModel):
    side: Literal["left", "right", "both", "none"]
    urgent: bool
    speech: str


def speak_text(text: str) -> None:
    """Speak text using macOS 'say' or pyttsx3 fallback."""
    if not text:
        return
    print(f"[SPEAK] {text}")
    if platform.system() == "Darwin":
        # Non-blocking macOS speech; swap to pyttsx3 if you prefer synchronous queue
        subprocess.Popen(["say", text])
        return
    try:
        import pyttsx3
        engine = pyttsx3.init()
        engine.say(text)
        engine.runAndWait()
    except Exception as exc:
        print(f"[TTS WARNING] Could not play audio: {exc}")


async def trigger_vibration(
    http_client: httpx.AsyncClient,
    esp32_base_url: str,
    side: str,
    urgent: bool,
    dry_run: bool = False,
) -> None:
    """Send HTTP vibration command to the ESP32-CAM."""
    if side == "none":
        return
    duration_ms = 450 if urgent else 250
    url = f"{esp32_base_url}/vibrate"
    params = {"side": side, "ms": duration_ms}

    if dry_run:
        print(f"[HAPTIC DRY-RUN] {url} params={params}")
        return

    try:
        resp = await http_client.get(url, params=params, timeout=1.0)
        if resp.status_code != 200:
            print(f"[HAPTIC WARNING] HTTP {resp.status_code}: {resp.text}")
    except Exception as exc:
        print(f"[HAPTIC WARNING] Could not reach ESP32 at {esp32_base_url}: {exc}")


async def run_assistant(
    stream_source: str | int,
    esp32_base_url: str,
    model_name: str,
    interval_sec: float,
    dry_run_haptics: bool,
    show_preview: bool,
) -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("Missing GEMINI_API_KEY in environment or .env file.")

    client = genai.Client(api_key=api_key)

    cap = cv2.VideoCapture(stream_source)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video source: {stream_source}")

    print(f"[INFO] Connected to video source: {stream_source}")
    print(f"[INFO] Model: {model_name} | Interval: {interval_sec}s")
    print("[INFO] Press 'q' in preview window or Ctrl+C to quit.")

    last_sent = 0.0
    last_spoken = ""

    async with httpx.AsyncClient() as http_client:
        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    print("[WARNING] Frame read failed, retrying...")
                    await asyncio.sleep(0.2)
                    continue

                if show_preview:
                    cv2.imshow("BlindGlasses View", frame)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break

                now = time.monotonic()
                if now - last_sent < interval_sec:
                    await asyncio.sleep(0.02)
                    continue

                last_sent = now

                # Resize to 640x480 and encode JPEG to keep payload small & fast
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
                            "Check for obstacles or hazards ahead.",
                        ],
                        config=types.GenerateContentConfig(
                            system_instruction=SYSTEM_PROMPT,
                            response_mime_type="application/json",
                            response_schema=NavigationCue,
                            temperature=0.2,
                        ),
                    )
                    cue = NavigationCue.model_validate_json(response.text)
                    print(f"[AI] side={cue.side} urgent={cue.urgent} speech={cue.speech!r}")

                    await trigger_vibration(
                        http_client,
                        esp32_base_url,
                        cue.side,
                        cue.urgent,
                        dry_run=dry_run_haptics,
                    )

                    if cue.speech and cue.speech != last_spoken:
                        speak_text(cue.speech)
                        last_spoken = cue.speech
                    elif not cue.speech:
                        last_spoken = ""

                except json.JSONDecodeError as exc:
                    print(f"[AI WARNING] Invalid JSON from model: {exc}")
                except Exception as exc:
                    print(f"[AI ERROR] {exc}")

        except KeyboardInterrupt:
            print("\n[INFO] Stopping assistant...")
        finally:
            cap.release()
            if show_preview:
                cv2.destroyAllWindows()


def main() -> None:
    parser = argparse.ArgumentParser(description="Blind Glasses Gemini Assistant")
    parser.add_argument("--webcam", action="store_true", help="Use local webcam (index 0) instead of ESP32-CAM")
    parser.add_argument("--stream-url", default=os.getenv("ESP32_STREAM_URL", "http://192.168.4.1:81/stream"))
    parser.add_argument("--esp32-url", default=os.getenv("ESP32_BASE_URL", "http://192.168.4.1"))
    parser.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"))
    parser.add_argument("--interval", type=float, default=float(os.getenv("FRAME_INTERVAL_SEC", "1.2")))
    parser.add_argument("--no-preview", action="store_true", help="Disable OpenCV preview window")
    args = parser.parse_args()

    source: str | int = 0 if args.webcam else args.stream_url

    asyncio.run(
        run_assistant(
            stream_source=source,
            esp32_base_url=args.esp32_url,
            model_name=args.model,
            interval_sec=args.interval,
            dry_run_haptics=args.webcam,
            show_preview=not args.no_preview,
        )
    )


if __name__ == "__main__":
    main()
