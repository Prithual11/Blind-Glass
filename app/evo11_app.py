"""
evo11 Companion App Server - Smart Blind Glasses Control Center

Serves the evo11 mobile/desktop PWA and coordinates:
  - Live ESP32-CAM or Mac webcam MJPEG streaming + object detection boxes
  - Fast streaming Gemini vision (Scene guide, Read Text OCR, Find Item)
  - ESP32-CAM left/right haptic motor triggers (/vibrate)
  - Song Mode + Spotify playback & automatic volume ducking
  - Real-time Server-Sent Events (SSE) updates to the evo11 UI
"""

import argparse
import base64
import json
import os
import queue
import sys
import threading
import time
import urllib.request
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import cv2
import numpy as np
from dotenv import load_dotenv, set_key
from google import genai
from google.genai import types

ROOT_DIR = Path(__file__).resolve().parent.parent
PYTHON_DIR = ROOT_DIR / "python"
STATIC_DIR = Path(__file__).resolve().parent / "static"
DATA_DIR = Path(os.getenv("EVO11_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
PEOPLE_DIR = Path(__file__).resolve().parent / "known_people"
USERS_DIR = DATA_DIR / "users"
ENV_PATH = PYTHON_DIR / ".env"

if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from auth_store import AuthStore  # noqa: E402
from blind_glasses_vision import (  # noqa: E402
    FALLBACK_MODELS,
    DetectedObject,
    MusicPlayer,
    SceneReport,
    SpotifyController,
    VoiceSpeaker,
    draw_boxes,
    stream_vision_model,
)
from people_recognizer import PeopleRecognizer  # noqa: E402

load_dotenv(ENV_PATH)

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def build_task_prompt(task_mode: str, query: str = "") -> str | None:
    if task_mode == "ocr":
        return (
            "Read any visible text, signs, labels, or screens in the image.\n"
            "Reply in EXACTLY 4 lines:\n"
            'SEE: <short exact summary of the text you see (max 18 words)>\n'
            "DO: none\n"
            "VIB: none\n"
            "BOX: <text ymin xmin ymax xmax (0-1000)>"
        )
    if task_mode == "find" and query.strip():
        target = query.strip()[:40]
        return (
            f'Find "{target}" in this image and tell where it is (left, center, right, near, far).\n'
            "Reply in EXACTLY 4 lines:\n"
            f'SEE: <whether "{target}" is visible and its location in 4-10 words>\n'
            f'DO: <if "{target}" is visible, say "Go left" or "Go right" or "Reach ahead" toward it; else none>\n'
            "VIB: <left | right | both | none>\n"
            f"BOX: <{target} ymin xmin ymax xmax (0-1000)>"
        )
    return None


class Evo11Engine:
    """Thread-safe controller backing the evo11 web/PWA interface."""

    def __init__(self, initial_source: str = "off") -> None:
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.sse_clients: list[queue.Queue[str]] = []

        self.api_key = os.getenv("GEMINI_API_KEY", "")
        self.esp32_ip = os.getenv("ESP32_IP", "192.168.4.1")
        self.model_name = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")
        self.source_mode = initial_source if initial_source in ("esp32", "off") else "off"
        self.scanning = True
        self.song_mode = False
        self.music_provider = "local"
        self.music_label = "Music Hub"
        self.with_boxes = True
        self.interval_sec = float(os.getenv("FRAME_INTERVAL_SEC", "0.25"))
        self.gemini_interval_sec = float(os.getenv("GEMINI_INTERVAL_SEC", "4.5"))
        self.speech_rate = 240
        self.browser_tts = bool(os.getenv("RENDER"))
        self.esp32_connected = False

        self.latest_frame: np.ndarray | None = None
        self.latest_jpeg: bytes | None = None
        self.latest_report: SceneReport | None = None
        self.recognized_people: list[dict] = []
        self.motor_status = "OFF"
        self.last_error = ""
        self.analyzing = False
        self.force_scan = False
        self.pending_task_mode = "guide"
        self.pending_query = ""
        self._last_scan = 0.0
        self._last_face_scan = 0.0
        self._face_busy = False
        self._last_gemini_scan = 0.0
        self._last_gemini_thumb: np.ndarray | None = None
        self._last_esp_ping = 0.0
        self._yolo_model = None
        self._yolo_lock = threading.Lock()
        self._yolo_ready = False

        self.auth_store = AuthStore(USERS_DIR)
        self.people_recognizer = PeopleRecognizer(PEOPLE_DIR)
        self.music_player = MusicPlayer(None)
        self.spotify = SpotifyController()
        self.speaker = VoiceSpeaker(
            rate=self.speech_rate,
            music_player=self.music_player,
            spotify=self.spotify,
        )

        self.client = self._make_client(self.api_key)
        self._cap: cv2.VideoCapture | None = None
        self._cap_source: str | int | None = None

        self._yolo_thread = threading.Thread(target=self._load_yolo_bg, daemon=True)
        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._vision_thread = threading.Thread(target=self._vision_loop, daemon=True)
        self._yolo_thread.start()
        self._capture_thread.start()
        self._vision_thread.start()

    def _load_yolo_bg(self) -> None:
        if os.getenv("DISABLE_YOLO", "").lower() in ("1", "true", "yes"):
            return
        if os.getenv("RENDER") and os.getenv("FORCE_YOLO", "").lower() not in ("1", "true", "yes"):
            return
        weights = ROOT_DIR / "yolo11n.pt"
        if not weights.is_file():
            return
        try:
            from ultralytics import YOLO

            model = YOLO(str(weights))
            # Warmup pass eliminates first-frame latency spike
            model.predict(np.zeros((320, 320, 3), dtype=np.uint8), imgsz=416, verbose=False)
            with self._yolo_lock:
                self._yolo_model = model
                self._yolo_ready = True
            print(f"[evo11] Fast YOLO11n warmed up from {weights.name}")
        except Exception as exc:
            print(f"[evo11] YOLO disabled: {exc}")

    def _scene_changed(self, frame: np.ndarray, threshold: float = 6.5) -> bool:
        gray = cv2.cvtColor(cv2.resize(frame, (64, 48)), cv2.COLOR_BGR2GRAY)
        if self._last_gemini_thumb is None:
            self._last_gemini_thumb = gray
            return True
        diff = float(np.mean(np.abs(gray.astype(np.float32) - self._last_gemini_thumb.astype(np.float32))))
        if diff >= threshold:
            self._last_gemini_thumb = gray
            return True
        return False

    def _run_fast_detect(self, frame: np.ndarray) -> tuple[SceneReport | None, list[dict]]:
        """Run fast local YOLO11n + familiar people recognition in <100ms."""
        objects: list[DetectedObject] = []
        person_boxes: list[list[int]] = []
        fh, fw = frame.shape[:2]

        if self._yolo_ready and self._yolo_model is not None:
            with self._yolo_lock:
                results = self._yolo_model.predict(frame, imgsz=416, conf=0.38, iou=0.45, verbose=False)
            if results:
                r0 = results[0]
                names = r0.names
                for box in r0.boxes:
                    cls_id = int(box.cls[0])
                    label = str(names.get(cls_id, "object"))
                    x1, y1, x2, y2 = [float(v) for v in box.xyxy[0].tolist()]
                    box_2d = [
                        int(max(0, min(1000, y1 * 1000 / max(1, fh)))),
                        int(max(0, min(1000, x1 * 1000 / max(1, fw)))),
                        int(max(0, min(1000, y2 * 1000 / max(1, fh)))),
                        int(max(0, min(1000, x2 * 1000 / max(1, fw)))),
                    ]
                    objects.append(DetectedObject(label=label, box_2d=box_2d))
                    if label == "person":
                        person_boxes.append(box_2d)

        now = time.monotonic()
        if (now - self._last_face_scan) >= 0.35 and not self._face_busy:
            self._last_face_scan = now
            self._face_busy = True
            try:
                self.recognized_people = self.people_recognizer.recognize_in_frame(
                    frame,
                    person_boxes_norm=person_boxes if person_boxes else None,
                )
            finally:
                self._face_busy = False
        people = self.recognized_people if (now - self._last_face_scan) <= 1.2 else []

        # Overlay recognized person/face boxes onto object boxes for display
        for p in people:
            tag = f"{p['name']} ({p['position']})" if p["known"] else "Face (Unknown)"
            objects.append(DetectedObject(label=tag, box_2d=p["box_2d"]))

        if not self._yolo_ready and not people:
            return None, []

        # Compute fast obstacle guidance from bounding boxes
        action = "—"
        vibration = "none"
        has_obstacle = False
        urgent = False
        left_blocked = False
        right_blocked = False
        center_blocked = False

        for obj in objects:
            if len(obj.box_2d) != 4:
                continue
            ymin, xmin, ymax, xmax = obj.box_2d
            area = ((xmax - xmin) * (ymax - ymin)) / 1_000_000.0
            cx = (xmin + xmax) / 2000.0
            if area >= 0.14 or ymax >= 780:
                if cx < 0.36:
                    left_blocked = True
                elif cx > 0.64:
                    right_blocked = True
                else:
                    center_blocked = True

        if center_blocked or (left_blocked and right_blocked):
            has_obstacle = True
            if not left_blocked:
                action, vibration = "Go left", "left"
            elif not right_blocked:
                action, vibration = "Go right", "right"
            else:
                action, vibration, urgent = "Stop", "both", True
        elif left_blocked:
            has_obstacle = True
            action, vibration = "Go right", "right"
        elif right_blocked:
            has_obstacle = True
            action, vibration = "Go left", "left"

        known_hits = [p for p in people if p["known"]]
        if known_hits:
            first = known_hits[0]
            seeing = f"{first['name']} {first['position']}"
        elif objects:
            top_labels = []
            for o in objects[:3]:
                if o.label not in top_labels:
                    top_labels.append(o.label)
            seeing = ", ".join(top_labels)
        else:
            seeing = "Path looks clear"

        spoken = ""
        for p in known_hits:
            if self.people_recognizer.should_announce(p["name"], cooldown_sec=15.0):
                spoken = f"{p['name']} is {p['position']}"
                break
        if not spoken:
            spoken = f"{seeing}, {action}" if has_obstacle else seeing

        return (
            SceneReport(
                objects=objects,
                seeing=seeing,
                action=action,
                has_obstacle=has_obstacle,
                vibration=vibration,
                urgent=urgent,
                spoken_text=spoken,
            ),
            people,
        )

    def _make_client(self, key: str) -> genai.Client | None:
        if not key or key == "your_api_key_here":
            return None
        return genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                timeout=10000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def _broadcast(self, extra: dict | None = None) -> None:
        payload = self.get_state_dict()
        if extra:
            payload.update(extra)
        msg = f"data: {json.dumps(payload)}\n\n"
        with self.lock:
            alive: list[queue.Queue[str]] = []
            for q in self.sse_clients:
                try:
                    q.put_nowait(msg)
                    alive.append(q)
                except queue.Full:
                    pass
            self.sse_clients = alive

    def subscribe_sse(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=32)
        with self.lock:
            self.sse_clients.append(q)
        return q

    def unsubscribe_sse(self, q: queue.Queue[str]) -> None:
        with self.lock:
            if q in self.sse_clients:
                self.sse_clients.remove(q)

    def get_state_dict(self) -> dict:
        rep = self.latest_report
        if self.music_provider != "local" or self.music_label != "Music Hub":
            song_label = self.music_label
        elif self.spotify.enabled or not self.music_player.has_tracks:
            song_label = self.spotify.current_name
        else:
            song_label = self.music_player.current_name
        return {
            "app": "evo11",
            "source_mode": self.source_mode,
            "scanning": self.scanning,
            "analyzing": self.analyzing,
            "song_mode": self.song_mode,
            "song_label": song_label,
            "music_provider": self.music_provider,
            "spotify_enabled": self.spotify.enabled,
            "muted": self.speaker.muted,
            "browser_tts": self.browser_tts,
            "speech_rate": self.speaker.rate,
            "interval_sec": self.interval_sec,
            "with_boxes": self.with_boxes,
            "model": self.model_name,
            "esp32_ip": self.esp32_ip,
            "esp32_connected": self.esp32_connected,
            "has_api_key": bool(self.client),
            "motor_status": self.motor_status,
            "last_error": self.last_error,
            "seeing": rep.seeing if rep else "Waiting for camera...",
            "action": rep.action if rep else "—",
            "has_obstacle": rep.has_obstacle if rep else False,
            "urgent": rep.urgent if rep else False,
            "vibration": rep.vibration if rep else "none",
            "spoken_text": rep.spoken_text if rep else "",
            "objects": [o.model_dump() for o in rep.objects] if rep else [],
            "people": self.people_recognizer.list_people(),
            "recognized_people": self.recognized_people,
            "yolo_ready": self._yolo_ready,
        }

    def set_camera_source(self, mode: str) -> None:
        if mode not in ("esp32", "off"):
            return
        with self.lock:
            self.source_mode = mode
            self.last_error = ""
            if mode == "off":
                self.latest_frame = None
                self.latest_jpeg = None
        self._broadcast()

    def trigger_vibration(self, side: str, ms: int = 300) -> str:
        side = side.lower().strip()
        if side not in ("left", "right", "both", "none"):
            return "OFF"
        if side == "none":
            self.motor_status = "OFF"
            return "OFF"

        if self.source_mode == "esp32" or self.esp32_connected:
            try:
                url = f"http://{self.esp32_ip}/vibrate?side={side}&ms={ms}"
                with urllib.request.urlopen(url, timeout=1.0) as resp:
                    resp.read()
                self.esp32_connected = True
                self.motor_status = f"{side.upper()} ({ms}ms)"
                self._broadcast()
                return self.motor_status
            except Exception:
                self.esp32_connected = False

        self.motor_status = f"{side.upper()} ({ms}ms SIM)"
        self._broadcast()
        return self.motor_status

    def _maybe_speak(self, report: SceneReport, force_speak: bool = False) -> None:
        if not report.spoken_text:
            return
        should_speak = force_speak or (not self.song_mode) or report.has_obstacle
        if not should_speak:
            return
        if not self.browser_tts:
            self.speaker.speak(
                report.spoken_text,
                urgent=report.urgent,
                is_obstacle=report.has_obstacle,
            )

    def _analyze_jpeg(
        self,
        jpeg_bytes: bytes,
        task_mode: str = "guide",
        query: str = "",
        force_speak: bool = False,
        people: list[dict] | None = None,
    ) -> SceneReport:
        if self.client is None:
            raise RuntimeError("Missing GEMINI_API_KEY. Set it in evo11 Settings.")

        custom_prompt = build_task_prompt(task_mode, query)
        ordered = [self.model_name] + [m for m in FALLBACK_MODELS if m != self.model_name]
        last_exc: Exception | None = None

        def _on_early(early_rep: SceneReport) -> None:
            merged = self._merge_people_into_report(early_rep, people or [], announce=False)
            self.latest_report = merged
            self.trigger_vibration(merged.vibration, 400 if merged.urgent else 250)
            self._maybe_speak(merged, force_speak=force_speak)
            self._broadcast(
                {"speak_now": force_speak or (not self.song_mode) or merged.has_obstacle}
            )

        for candidate in ordered:
            try:
                report = stream_vision_model(
                    self.client,
                    candidate,
                    jpeg_bytes,
                    on_early_text=_on_early,
                    with_boxes=self.with_boxes,
                    custom_prompt=custom_prompt,
                )
                if candidate != self.model_name:
                    self.model_name = candidate
                return report
            except Exception as exc:
                last_exc = exc
        raise last_exc if last_exc else RuntimeError("All vision models failed")

    def _merge_people_into_report(
        self,
        rep: SceneReport,
        people: list[dict],
        announce: bool = True,
    ) -> SceneReport:
        if not people:
            return rep
        known_hits = [p for p in people if p["known"]]
        for p in people:
            tag = f"{p['name']} ({p['position']})" if p["known"] else "Face (Unknown)"
            rep.objects.append(DetectedObject(label=tag, box_2d=p["box_2d"]))
        if known_hits:
            first = known_hits[0]
            if not announce or self.people_recognizer.should_announce(first["name"], cooldown_sec=12.0):
                rep.seeing = f"{first['name']} {first['position']}. {rep.seeing}"
                rep.spoken_text = f"{first['name']} is {first['position']}"
        return rep

    def analyze_external_jpeg(self, jpeg_bytes: bytes, task_mode: str = "guide", query: str = "") -> dict:
        with self.lock:
            is_forced = self.force_scan
            if task_mode == "guide" and self.pending_task_mode != "guide":
                task_mode = self.pending_task_mode
                query = self.pending_query
                self.pending_task_mode = "guide"
                self.pending_query = ""
                self.force_scan = False
            elif is_forced:
                self.force_scan = False

        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        now = time.monotonic()

        fast_rep: SceneReport | None = None
        people: list[dict] = []
        if frame is not None:
            fast_rep, people = self._run_fast_detect(frame)
            self.recognized_people = people
            if fast_rep is not None:
                self.latest_report = fast_rep
                self.last_error = ""
                self.trigger_vibration(fast_rep.vibration, 400 if fast_rep.urgent else 250)

        need_gemini = (
            task_mode != "guide"
            or is_forced
            or fast_rep is None
            or (
                (now - self._last_gemini_scan >= self.gemini_interval_sec)
                and (frame is None or self._scene_changed(frame))
            )
        )

        if not need_gemini and fast_rep is not None:
            self._maybe_speak(fast_rep, force_speak=False)
            self._broadcast({"speak_now": (not self.song_mode) or fast_rep.has_obstacle})
            return self.get_state_dict()

        if self.client is None:
            if fast_rep is not None:
                self._maybe_speak(fast_rep, force_speak=False)
                self._broadcast({"speak_now": (not self.song_mode) or fast_rep.has_obstacle})
            elif task_mode != "guide" or is_forced:
                self.last_error = "Set your Gemini API key in Settings for OCR and Find Item."
                self._broadcast()
            return self.get_state_dict()

        self.analyzing = True
        self._broadcast()
        try:
            force_speak = task_mode != "guide"
            rep = self._analyze_jpeg(jpeg_bytes, task_mode, query, force_speak=force_speak, people=people)
            self._last_gemini_scan = now
            rep = self._merge_people_into_report(rep, people, announce=False)
            self.latest_report = rep
            self.last_error = ""
            self.trigger_vibration(rep.vibration, 400 if rep.urgent else 250)
            self._maybe_speak(rep, force_speak=force_speak)
            self._broadcast({"speak_now": (not self.song_mode or rep.has_obstacle or force_speak)})
            return self.get_state_dict()
        except Exception as exc:
            self.last_error = str(exc)[:120]
            self._broadcast()
            raise
        finally:
            self.analyzing = False

    def _capture_loop(self) -> None:
        while not self.stop_event.is_set():
            self.speaker.is_busy()
            self.music_player.tick()
            self.spotify.tick()

            mode = self.source_mode
            if mode != "esp32":
                if self._cap is not None:
                    self._cap.release()
                    self._cap = None
                    self._cap_source = None
                time.sleep(0.1)
                continue

            target = f"http://{self.esp32_ip}:81/stream"
            if self._cap is None or self._cap_source != target:
                if self._cap is not None:
                    self._cap.release()
                self._cap = cv2.VideoCapture(target)
                self._cap_source = target
                if not self._cap.isOpened():
                    self.last_error = f"Cannot open ESP32-CAM at {target}"
                    self.esp32_connected = False
                    self._broadcast()
                    self._cap.release()
                    self._cap = None
                    time.sleep(1.5)
                    continue
                self.esp32_connected = True
                self.last_error = ""
                self._broadcast()

            ok, frame = self._cap.read()
            if not ok or frame is None:
                if mode == "esp32":
                    self.esp32_connected = False
                time.sleep(0.05)
                continue

            if mode == "esp32":
                self.esp32_connected = True

            with self.lock:
                self.latest_frame = frame.copy()

            annotated = draw_boxes(frame.copy(), self.latest_report) if self.with_boxes else frame.copy()
            ok_jpg, enc = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
            if ok_jpg:
                with self.lock:
                    self.latest_jpeg = enc.tobytes()

            time.sleep(0.03)

        if self._cap is not None:
            self._cap.release()

    def _vision_loop(self) -> None:
        while not self.stop_event.is_set():
            now = time.monotonic()
            if (now - self._last_esp_ping) >= 4.0 and self.source_mode != "esp32":
                self._last_esp_ping = now
                try:
                    with urllib.request.urlopen(f"http://{self.esp32_ip}/", timeout=0.4) as r:
                        self.esp32_connected = (r.status == 200)
                except Exception:
                    self.esp32_connected = False

            should_run = self.force_scan or (
                self.scanning and (now - self._last_scan >= self.interval_sec)
            )
            if not should_run or self.source_mode == "off":
                time.sleep(0.04)
                continue

            with self.lock:
                frame = None if self.latest_frame is None else self.latest_frame.copy()
                task_mode = self.pending_task_mode
                query = self.pending_query
                is_forced = self.force_scan
                self.pending_task_mode = "guide"
                self.pending_query = ""
                self.force_scan = False

            if frame is None:
                time.sleep(0.05)
                continue

            self._last_scan = now
            fast_rep, people = self._run_fast_detect(frame)
            self.recognized_people = people
            if fast_rep is not None:
                self.latest_report = fast_rep
                self.last_error = ""
                self.trigger_vibration(fast_rep.vibration, 400 if fast_rep.urgent else 250)
                self._maybe_speak(fast_rep, force_speak=False)
                self._broadcast({"speak_now": (not self.song_mode) or fast_rep.has_obstacle})

            need_gemini = (
                task_mode != "guide"
                or is_forced
                or fast_rep is None
                or (
                    (now - self._last_gemini_scan >= self.gemini_interval_sec)
                    and self._scene_changed(frame)
                )
            )

            if not need_gemini or (self.client is None and fast_rep is not None):
                continue

            self.analyzing = True
            self._broadcast()

            try:
                resized = cv2.resize(frame, (320, 240))
                ok, jpg = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 55])
                if ok:
                    force_voice = task_mode != "guide"
                    rep = self._analyze_jpeg(jpg.tobytes(), task_mode, query, force_speak=force_voice, people=people)
                    self._last_gemini_scan = now
                    rep = self._merge_people_into_report(rep, people, announce=False)
                    self.latest_report = rep
                    self.last_error = ""
                    self.trigger_vibration(rep.vibration, 400 if rep.urgent else 250)
                    self._maybe_speak(rep, force_speak=force_voice)
                    self._broadcast(
                        {
                            "speak_now": force_voice or (not self.song_mode) or rep.has_obstacle
                        }
                    )
            except Exception as exc:
                self.last_error = str(exc)[:120]
                self._broadcast()
            finally:
                self.analyzing = False

    def update_settings(self, data: dict) -> None:
        if "esp32_ip" in data and data["esp32_ip"].strip():
            self.esp32_ip = data["esp32_ip"].strip()
            set_key(str(ENV_PATH), "ESP32_IP", self.esp32_ip)
        if "model" in data and data["model"].strip():
            self.model_name = data["model"].strip()
            set_key(str(ENV_PATH), "GEMINI_MODEL", self.model_name)
        if "api_key" in data and data["api_key"].strip():
            self.api_key = data["api_key"].strip()
            self.client = self._make_client(self.api_key)
            set_key(str(ENV_PATH), "GEMINI_API_KEY", self.api_key)
        self.last_error = ""
        self._broadcast()

    def shutdown(self) -> None:
        self.stop_event.set()
        self.speaker.stop_current()
        self.music_player.stop()


def make_handler(engine: Evo11Engine):
    class Evo11Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return  # Keep terminal clean

        def _send_json(
            self,
            data: dict,
            status: int = HTTPStatus.OK,
            extra_headers: list[tuple[str, str]] | None = None,
        ) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for h_name, h_val in extra_headers or []:
                self.send_header(h_name, h_val)
            self.end_headers()
            self.wfile.write(body)

        def _get_session_user(self) -> dict | None:
            auth_hdr = self.headers.get("Authorization", "")
            if auth_hdr.startswith("Bearer "):
                u = engine.auth_store.verify_token(auth_hdr[7:].strip())
                if u:
                    return u
            cookie_hdr = self.headers.get("Cookie", "")
            if cookie_hdr:
                c = SimpleCookie()
                try:
                    c.load(cookie_hdr)
                    if "evo11_session" in c:
                        return engine.auth_store.verify_token(c["evo11_session"].value)
                except Exception:
                    pass
            return None

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            path = urlparse(self.path).path

            if path == "/api/state":
                self._send_json(engine.get_state_dict())
                return

            if path == "/api/auth/me":
                user = self._get_session_user()
                profile = engine.auth_store.load_profile(user["uid"]) if user else None
                self._send_json({"user": user, "profile": profile, "backend": engine.auth_store.backend})
                return

            if path == "/api/profile/sync":
                user = self._get_session_user()
                if not user:
                    self._send_json({"ok": False, "message": "Sign in required."}, HTTPStatus.UNAUTHORIZED)
                    return
                self._send_json({"ok": True, "user": user, "profile": engine.auth_store.load_profile(user["uid"])})
                return

            if path == "/api/people":
                self._send_json({"people": engine.people_recognizer.list_people()})
                return

            if path == "/api/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                q = engine.subscribe_sse()
                try:
                    self.wfile.write(f"data: {json.dumps(engine.get_state_dict())}\n\n".encode())
                    self.wfile.flush()
                    while not engine.stop_event.is_set():
                        try:
                            msg = q.get(timeout=1.5)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    engine.unsubscribe_sse(q)
                return

            if path == "/video_feed":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while not engine.stop_event.is_set():
                        with engine.lock:
                            jpg = engine.latest_jpeg
                        if jpg:
                            header = (
                                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                + str(len(jpg)).encode()
                                + b"\r\n\r\n"
                            )
                            self.wfile.write(header + jpg + b"\r\n")
                            self.wfile.flush()
                        time.sleep(0.05)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                return

            # Static files
            rel = "index.html" if path == "/" else path.lstrip("/")
            file_path = (STATIC_DIR / rel).resolve()
            if not str(file_path).startswith(str(STATIC_DIR.resolve())) or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            data = file_path.read_bytes()
            mime = MIME_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            path = urlparse(self.path).path

            if path == "/api/analyze_frame":
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                if not raw:
                    self._send_json({"error": "Empty frame"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    state = engine.analyze_external_jpeg(raw)
                    self._send_json(state)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            try:
                body = self._read_json()
            except Exception:
                self._send_json({"error": "Invalid JSON"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/camera":
                engine.set_camera_source(body.get("source", "off"))
                self._send_json(engine.get_state_dict())
                return

            if path == "/api/auth/register":
                ok, msg, user = engine.auth_store.register(
                    str(body.get("username", "")),
                    str(body.get("password", "")),
                )
                if not ok or not user:
                    self._send_json({"ok": False, "message": msg}, HTTPStatus.BAD_REQUEST)
                    return
                token = engine.auth_store.issue_token(user)
                if isinstance(body.get("profile"), dict):
                    profile = engine.auth_store.save_profile(user["uid"], body["profile"])
                else:
                    profile = engine.auth_store.load_profile(user["uid"])
                cookie = f"evo11_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"
                self._send_json(
                    {"ok": True, "message": msg, "user": user, "token": token, "profile": profile},
                    extra_headers=[("Set-Cookie", cookie)],
                )
                return

            if path == "/api/auth/login":
                ok, msg, user = engine.auth_store.authenticate(
                    str(body.get("username", "")),
                    str(body.get("password", "")),
                )
                if not ok or not user:
                    self._send_json({"ok": False, "message": msg}, HTTPStatus.UNAUTHORIZED)
                    return
                token = engine.auth_store.issue_token(user)
                profile = engine.auth_store.load_profile(user["uid"])
                cookie = f"evo11_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"
                self._send_json(
                    {"ok": True, "message": msg, "user": user, "token": token, "profile": profile},
                    extra_headers=[("Set-Cookie", cookie)],
                )
                return

            if path == "/api/auth/logout":
                self._send_json(
                    {"ok": True},
                    extra_headers=[("Set-Cookie", "evo11_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")],
                )
                return

            if path == "/api/profile/sync":
                user = self._get_session_user()
                if not user:
                    self._send_json({"ok": False, "message": "Sign in required."}, HTTPStatus.UNAUTHORIZED)
                    return
                profile = engine.auth_store.save_profile(user["uid"], body)
                self._send_json({"ok": True, "user": user, "profile": profile})
                return

            if path == "/api/scan":
                if "scanning" in body:
                    engine.scanning = bool(body["scanning"])
                if body.get("now"):
                    with engine.lock:
                        engine.pending_task_mode = body.get("mode", "guide")
                        engine.pending_query = body.get("query", "")
                        engine.force_scan = True
                engine._broadcast()
                self._send_json(engine.get_state_dict())
                return

            if path == "/api/vibrate":
                status = engine.trigger_vibration(
                    body.get("side", "both"), int(body.get("ms", 300))
                )
                self._send_json({"motor_status": status})
                return

            if path == "/api/mode":
                if "song_mode" in body:
                    engine.song_mode = bool(body["song_mode"])
                    if engine.song_mode and not engine.music_player.has_tracks:
                        engine.spotify.enabled = True
                if "muted" in body:
                    engine.speaker.muted = bool(body["muted"])
                    if engine.speaker.muted:
                        engine.speaker.stop_current()
                if "browser_tts" in body:
                    engine.browser_tts = bool(body["browser_tts"])
                if "with_boxes" in body:
                    engine.with_boxes = bool(body["with_boxes"])
                if "speech_rate" in body:
                    engine.speaker.rate = max(140, min(320, int(body["speech_rate"])))
                if "interval_sec" in body:
                    engine.interval_sec = max(0.1, min(5.0, float(body["interval_sec"])))
                engine._broadcast()
                self._send_json(engine.get_state_dict())
                return

            if path in ("/api/spotify", "/api/music"):
                act = body.get("action", "playpause")
                query = body.get("query")
                if "provider" in body and str(body["provider"]).strip():
                    engine.music_provider = str(body["provider"]).strip()
                if "track_label" in body and str(body["track_label"]).strip():
                    engine.music_label = str(body["track_label"]).strip()[:40]
                if act == "start":
                    engine.song_mode = True
                    if query:
                        engine.music_label = str(query).strip()[:40]
                    engine.spotify.start(query)
                elif act == "playpause":
                    engine.song_mode = True
                    if engine.music_player.has_tracks:
                        engine.music_player.toggle_play_pause()
                    else:
                        engine.spotify.toggle_play_pause()
                elif act == "next":
                    if engine.music_player.has_tracks:
                        engine.music_player.next_track()
                    else:
                        engine.spotify.next_track()
                elif act == "prev":
                    engine.spotify.previous_track()
                engine._broadcast()
                self._send_json(engine.get_state_dict())
                return

            if path == "/api/settings":
                engine.update_settings(body)
                self._send_json(engine.get_state_dict())
                return

            if path == "/api/people/enroll":
                name = str(body.get("name", "")).strip()
                img_b64 = str(body.get("image_base64", "")).strip()
                if img_b64:
                    if "," in img_b64:
                        img_b64 = img_b64.split(",", 1)[1]
                    try:
                        img_bytes = base64.b64decode(img_b64)
                    except Exception:
                        self._send_json({"ok": False, "message": "Invalid base64 image."}, HTTPStatus.BAD_REQUEST)
                        return
                else:
                    with engine.lock:
                        frame = None if engine.latest_frame is None else engine.latest_frame.copy()
                    if frame is None:
                        self._send_json({"ok": False, "message": "No active camera frame to capture."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok_enc, enc = cv2.imencode(".jpg", frame)
                    if not ok_enc:
                        self._send_json({"ok": False, "message": "Failed to capture frame."}, HTTPStatus.INTERNAL_SERVER_ERROR)
                        return
                    img_bytes = enc.tobytes()

                ok, msg = engine.people_recognizer.enroll_person(name, img_bytes)
                engine._broadcast()
                status = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
                self._send_json({"ok": ok, "message": msg, "people": engine.people_recognizer.list_people()}, status)
                return

            if path == "/api/people/delete":
                name = str(body.get("name", "")).strip()
                deleted = engine.people_recognizer.delete_person(name)
                engine._broadcast()
                self._send_json({"ok": deleted, "people": engine.people_recognizer.list_people()})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return Evo11Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="evo11 - Smart Blind Glasses App")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument(
        "--source",
        choices=["esp32", "off"],
        default="off",
        help="Initial video source (default: off)",
    )
    args = parser.parse_args()

    engine = Evo11Engine(initial_source=args.source)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(engine))
    print(f"[evo11] Running at http://127.0.0.1:{args.port}")
    print("[evo11] Open on your phone or laptop on port", args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[evo11] Shutting down...")
    finally:
        engine.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
