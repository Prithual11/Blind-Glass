"""
Smart Blind Glasses - Gemini Live API Webcam & ESP32-CAM Test

Connects to Gemini Live API, streams frames from your laptop webcam (default)
or ESP32-CAM (--esp32), speaks what is in front of the camera, prints live
transcripts, and triggers left/right vibration (simulated or real ESP32).

Usage:
  export GEMINI_API_KEY="your_api_key_here"   # or put it in .env
  python live_test.py                         # test with Mac webcam
  python live_test.py --esp32                 # test with ESP32-CAM
"""

import argparse
import asyncio
import os
import platform
import subprocess
import time

import cv2
import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

MODEL_ID = os.getenv("GEMINI_LIVE_MODEL", "gemini-4-live")
ESP32_IP = os.getenv("ESP32_IP", "192.168.4.1")


def speak_fallback(text: str) -> None:
    """Speak transcript on macOS using built-in 'say' when PyAudio isn't used."""
    if not text.strip():
        return
    if platform.system() == "Darwin":
        subprocess.Popen(["say", text])


async def trigger_vibration(side: str, use_esp32: bool = False) -> str:
    """Trigger left/right vibration (simulated on screen, or real HTTP on ESP32)."""
    side = side.lower().strip()
    if not use_esp32:
        print(f"\n>>> MOTORS: Triggering {side.upper()} motor! (Simulation) <<<")
        return f"Simulated {side} motor triggered."

    url = f"http://{ESP32_IP}/vibrate"
    try:
        async with httpx.AsyncClient() as http:
            resp = await http.get(url, params={"side": side, "ms": 350}, timeout=1.0)
            print(f"\n>>> ESP32 MOTORS ({side.upper()}): {resp.text} <<<")
            return f"ESP32 {side} motor triggered."
    except Exception as exc:
        print(f"\n>>> ESP32 MOTOR ERROR: {exc} <<<")
        return f"Failed to reach ESP32: {exc}"


async def live_glasses_session(use_esp32: bool = False) -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError(
            "Missing GEMINI_API_KEY. Set it in .env or run: export GEMINI_API_KEY='your_key'"
        )

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    # Optional PyAudio output for raw 24kHz PCM audio from Gemini Live
    audio_stream = None
    pyaudio_instance = None
    try:
        import pyaudio  # type: ignore

        pyaudio_instance = pyaudio.PyAudio()
        audio_stream = pyaudio_instance.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=24000,
            output=True,
        )
        print("[AUDIO] Using PyAudio for direct Gemini Live voice playback.")
    except Exception:
        print("[AUDIO] PyAudio not installed; using macOS 'say' for spoken transcripts.")

    config = {
        "response_modalities": ["AUDIO"],
        "output_audio_transcription": {},
        "system_instruction": {
            "parts": [
                {
                    "text": (
                        "You are a real-time guide for a blind person wearing smart glasses. "
                        "Look at the camera feed, briefly describe what is in front of them, "
                        "and warn them about obstacles. Call trigger_vibration with side='left' "
                        "or side='right' whenever an obstacle is on one side."
                    )
                }
            ]
        },
        "tools": [
            {
                "function_declarations": [
                    {
                        "name": "trigger_vibration",
                        "description": "Trigger left or right motor vibration on glasses to avoid an obstacle",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "side": {
                                    "type": "STRING",
                                    "description": "left or right",
                                }
                            },
                            "required": ["side"],
                        },
                    }
                ]
            }
        ],
    }

    video_source: str | int = f"http://{ESP32_IP}:81/stream" if use_esp32 else 0
    stop_event = asyncio.Event()

    print(f"Connecting to Gemini Live API ({MODEL_ID})...")
    async with client.aio.live.connect(model=MODEL_ID, config=config) as session:
        print("\n=== Connected! ===")
        print("=== Hold objects in front of the camera. Press 'q' in the window to quit. ===\n")

        await session.send_client_content(
            turns={
                "role": "user",
                "parts": [
                    {
                        "text": "Tell me what is in front of me right now and guide me around obstacles."
                    }
                ],
            },
            turn_complete=True,
        )

        async def send_loop() -> None:
            cap = cv2.VideoCapture(video_source)
            if not cap.isOpened():
                print(f"[ERROR] Could not open camera source: {video_source}")
                stop_event.set()
                return

            last_sent = 0.0
            try:
                while not stop_event.is_set() and cap.isOpened():
                    ret, frame = cap.read()
                    if not ret:
                        await asyncio.sleep(0.05)
                        continue

                    cv2.imshow("Smart Glasses - Live Test (Press Q to quit)", frame)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        stop_event.set()
                        break

                    now = time.monotonic()
                    if now - last_sent >= 1.2:
                        last_sent = now
                        resized = cv2.resize(frame, (640, 480))
                        ok, buffer = cv2.imencode(
                            ".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 70]
                        )
                        if ok:
                            await session.send_realtime_input(
                                media=types.Blob(
                                    data=buffer.tobytes(), mime_type="image/jpeg"
                                )
                            )

                    await asyncio.sleep(0.03)
            finally:
                cap.release()
                cv2.destroyAllWindows()

        async def receive_loop() -> None:
            transcript_buffer = ""
            async for response in session.receive():
                if stop_event.is_set():
                    break

                server_content = response.server_content
                if server_content:
                    # 1. Play raw audio if PyAudio is available
                    if server_content.model_turn:
                        for part in server_content.model_turn.parts:
                            if part.inline_data and part.inline_data.data and audio_stream:
                                audio_stream.write(part.inline_data.data)
                            elif part.text:
                                print(f"Gemini: {part.text}", end="", flush=True)

                    # 2. Print & speak output audio transcription
                    if getattr(server_content, "output_transcription", None):
                        chunk = server_content.output_transcription.text or ""
                        if chunk:
                            print(chunk, end="", flush=True)
                            transcript_buffer += chunk

                    if getattr(server_content, "turn_complete", False):
                        if transcript_buffer:
                            print()  # newline after turn
                            if not audio_stream:
                                speak_fallback(transcript_buffer)
                            transcript_buffer = ""

                # 3. Execute vibration tool calls
                if response.tool_call:
                    for fc in response.tool_call.function_calls:
                        result = await trigger_vibration(
                            side=fc.args.get("side", "both"),
                            use_esp32=use_esp32,
                        )
                        await session.send_tool_response(
                            function_responses=[
                                types.FunctionResponse(
                                    name=fc.name,
                                    id=fc.id,
                                    response={"result": result},
                                )
                            ]
                        )

        try:
            await asyncio.gather(send_loop(), receive_loop())
        finally:
            if audio_stream:
                audio_stream.stop_stream()
                audio_stream.close()
            if pyaudio_instance:
                pyaudio_instance.terminate()


def main() -> None:
    parser = argparse.ArgumentParser(description="Gemini Live Smart Glasses Test")
    parser.add_argument(
        "--esp32",
        action="store_true",
        help="Use ESP32-CAM stream & real /vibrate endpoint instead of laptop webcam",
    )
    args = parser.parse_args()
    try:
        asyncio.run(live_glasses_session(use_esp32=args.esp32))
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
