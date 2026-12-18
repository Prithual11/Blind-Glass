"""
Smart Blind Glasses - Fast Object Detection, Short Speech & Song Mode

Modes:
  - Normal Mode : Continuously detects objects, shows live text + boxes, and
                  speaks ultra-short descriptions + left/right avoidance.
  - Song Mode   : Keeps scanning & showing live text/boxes continuously,
                  stays SILENT for normal objects so songs aren't interrupted,
                  and ONLY speaks short "Go left" / "Go right" / "Stop" alerts
                  when an obstacle is in your path.

Optional Built-in Song Player (macOS):
  Pass `--music path/to/song.mp3` (or a folder of songs, or put audio files in
  `python/songs/`). You can also play songs from Spotify/YouTube/Apple Music
  and simply turn on Song Mode with the `S` key.

Controls in video window:
  S     : Toggle Song Mode (Quiet for non-obstacles) ON / OFF
  P     : Play / Pause loaded song
  N     : Next song (when folder/playlist loaded)
  M     : Mute / Unmute all voice
  SPACE : Scan immediately
  Q     : Quit
"""

import argparse
import asyncio
import os
import platform
import signal
import subprocess
import textwrap
import threading
import time
import urllib.parse
from pathlib import Path

import cv2
import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

FALLBACK_MODELS = [
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemma-4-26b-a4b-it",
]

AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg"}

STREAM_PROMPT = """
Blind-glasses vision guide. Be ULTRA SHORT. Look at people, held items, and any obstacle in front of the camera.
Reply in EXACTLY 4 lines:
SEE: <3 to 6 words only, e.g. "Man holding pen" or "Chair on left". NEVER say "path is clear">
DO: <If ANY object, person, or wall is close or blocking left/center/right, guide to the clear side: "Go left", "Go right", "Step left", "Step right", "Go back", or "Stop". If completely open, write: none>
VIB: <left | right | both | none>
BOX: <label ymin xmin ymax xmax (0-1000), separated by | >
""".strip()

FAST_STREAM_PROMPT = """
Blind-glasses vision guide. Be ULTRA SHORT. Look at people, held items, and any obstacle in front of the camera.
Reply in EXACTLY 3 lines:
SEE: <3 to 6 words only, e.g. "Man holding pen" or "Chair on left". NEVER say "path is clear">
DO: <If ANY object, person, or wall is close or blocking left/center/right, guide to the clear side: "Go left", "Go right", "Step left", "Step right", "Go back", or "Stop". If completely open, write: none>
VIB: <left | right | both | none>
""".strip()


class DetectedObject(BaseModel):
    label: str
    box_2d: list[int] = Field(default_factory=list)


class SceneReport(BaseModel):
    objects: list[DetectedObject] = Field(default_factory=list)
    seeing: str
    action: str
    has_obstacle: bool = False
    vibration: str = "none"
    urgent: bool = False
    spoken_text: str = ""


def parse_stream_report(text: str) -> SceneReport:
    """Parse the compact 4-line streaming format into a SceneReport."""
    seeing = ""
    action = "none"
    vibration = "none"
    objects: list[DetectedObject] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        upper = line.upper()
        if upper.startswith("SEE:"):
            seeing = line[4:].strip()
        elif upper.startswith("DO:"):
            action = line[3:].strip()
        elif upper.startswith("VIB:"):
            val = line[4:].strip().lower()
            if val in ("left", "right", "both", "none"):
                vibration = val
        elif upper.startswith("BOX:"):
            raw_boxes = line[4:].strip()
            for item in raw_boxes.split("|"):
                parts = item.strip().split()
                if len(parts) >= 5:
                    try:
                        coords = [int(float(x)) for x in parts[-4:]]
                        label = " ".join(parts[:-4]).strip()
                        if label:
                            objects.append(DetectedObject(label=label, box_2d=coords))
                    except ValueError:
                        pass

    if not seeing:
        seeing = text.strip().splitlines()[0] if text.strip() else "Scanning"

    for phrase in ("path is clear.", "path is clear", "Path is clear.", "Path is clear"):
        seeing = seeing.replace(phrase, "").strip()

    has_obstacle = action.lower() not in ("", "none", "clear", "path is clear")
    urgent = "stop" in action.lower() or "back" in action.lower() or vibration == "both"

    # Keep speech ultra short so it doesn't lag behind or drown out songs
    if has_obstacle:
        spoken_text = f"{seeing}, {action}"
    else:
        spoken_text = seeing

    return SceneReport(
        objects=objects,
        seeing=seeing,
        action=action if has_obstacle else "—",
        has_obstacle=has_obstacle,
        vibration=vibration,
        urgent=urgent,
        spoken_text=spoken_text.strip(" .,"),
    )


class SpotifyController:
    """Controls the macOS Spotify desktop app via AppleScript without blocking UI."""

    def __init__(self) -> None:
        self.enabled = False
        self.ducked = False
        self._saved_volume: int | None = None
        self._track_label = "Spotify"
        self._last_poll = 0.0
        self._polling = False

    def _run_osa(self, script: str, timeout: float = 1.5) -> str:
        if platform.system() != "Darwin":
            return ""
        try:
            res = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return res.stdout.strip()
        except Exception:
            return ""

    def _bg(self, script: str) -> None:
        threading.Thread(target=self._run_osa, args=(script,), daemon=True).start()

    @property
    def current_name(self) -> str:
        return self._track_label

    def _send_windows_media_key(self, vk_code: int) -> None:
        if platform.system() != "Windows":
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, 2, 0)
        except Exception:
            pass

    def start(self, query: str | None = None) -> None:
        self.enabled = True
        if os.getenv("RENDER"):
            return
        sys_name = platform.system()
        if sys_name == "Windows":
            if query:
                import webbrowser

                q = query.strip()
                url = q if q.startswith(("http://", "https://", "spotify:")) else f"https://open.spotify.com/search/{urllib.parse.quote(q)}"
                webbrowser.open(url)
            else:
                self._send_windows_media_key(0xB3)
            return
        if sys_name != "Darwin":
            return

        def _launch():
            subprocess.run(["open", "-a", "Spotify"], check=False)
            time.sleep(1.0)
            if query:
                q = query.strip()
                if q.startswith("spotify:"):
                    self._run_osa(f'tell application "Spotify" to play track "{q}"', timeout=3.0)
                elif "open.spotify.com/" in q:
                    # Convert https://open.spotify.com/track/ID?... -> spotify:track:ID
                    parts = urllib.parse.urlparse(q).path.strip("/").split("/")
                    if len(parts) >= 2:
                        uri = f"spotify:{parts[0]}:{parts[1]}"
                        self._run_osa(f'tell application "Spotify" to play track "{uri}"', timeout=3.0)
                    else:
                        subprocess.run(["open", q], check=False)
                else:
                    encoded = urllib.parse.quote(q)
                    subprocess.run(["open", f"spotify:search:{encoded}"], check=False)
                    print(f"[SPOTIFY] Opened search in Spotify for: {q}")
            else:
                self._run_osa('tell application "Spotify" to play', timeout=3.0)
                print("[SPOTIFY] Playback started")

        threading.Thread(target=_launch, daemon=True).start()

    def toggle_play_pause(self) -> None:
        self.enabled = True
        if os.getenv("RENDER"):
            return
        if platform.system() == "Windows":
            self._send_windows_media_key(0xB3)
            return
        self._bg(
            'if application "Spotify" is not running then\n'
            '  tell application "Spotify" to activate\n'
            '  delay 0.8\n'
            'end if\n'
            'tell application "Spotify" to playpause'
        )
        print("[SPOTIFY] Play/Pause")

    def next_track(self) -> None:
        self.enabled = True
        if os.getenv("RENDER"):
            return
        if platform.system() == "Windows":
            self._send_windows_media_key(0xB0)
            return
        self._bg('if application "Spotify" is running then tell application "Spotify" to next track')
        self._last_poll = 0.0
        print("[SPOTIFY] Next track")

    def previous_track(self) -> None:
        self.enabled = True
        if os.getenv("RENDER"):
            return
        if platform.system() == "Windows":
            self._send_windows_media_key(0xB1)
            return
        self._bg('if application "Spotify" is running then tell application "Spotify" to previous track')
        self._last_poll = 0.0
        print("[SPOTIFY] Previous track")

    def duck(self) -> None:
        if not self.enabled or self.ducked or platform.system() != "Darwin":
            return
        self.ducked = True

        def _do_duck():
            out = self._run_osa(
                'if application "Spotify" is running then\n'
                '  tell application "Spotify"\n'
                '    if player state is playing then\n'
                '      set v to sound volume\n'
                '      set sound volume to 18\n'
                '      return v\n'
                '    end if\n'
                '  end tell\n'
                'end if'
            )
            if out.isdigit():
                self._saved_volume = int(out)

        threading.Thread(target=_do_duck, daemon=True).start()

    def unduck(self) -> None:
        if not self.ducked or platform.system() != "Darwin":
            return
        self.ducked = False
        vol = self._saved_volume if self._saved_volume is not None else 80
        self._saved_volume = None
        self._bg(
            f'if application "Spotify" is running then tell application "Spotify" to set sound volume to {vol}'
        )

    def tick(self) -> None:
        if not self.enabled or self._polling or platform.system() != "Darwin":
            return
        now = time.monotonic()
        if now - self._last_poll < 3.0:
            return
        self._last_poll = now
        self._polling = True

        def _poll():
            try:
                out = self._run_osa(
                    'if application "Spotify" is running then\n'
                    '  tell application "Spotify"\n'
                    '    if player state is playing then\n'
                    '      return (name of current track) & " - " & (artist of current track)\n'
                    '    else\n'
                    '      return "Spotify (Paused)"\n'
                    '    end if\n'
                    '  end tell\n'
                    'else\n'
                    '  return "Spotify"\n'
                    'end if'
                )
                if out:
                    self._track_label = out[:20]
            finally:
                self._polling = False

        threading.Thread(target=_poll, daemon=True).start()


class MusicPlayer:
    """Lightweight local audio player using macOS afplay with pause/resume."""

    def __init__(self, path: str | None) -> None:
        self.tracks: list[Path] = []
        self.index = 0
        self.playing = False
        self.paused_by_user = False
        self.ducked = False
        self._proc: subprocess.Popen | None = None

        if path:
            p = Path(path).expanduser()
            if p.is_file() and p.suffix.lower() in AUDIO_EXTS:
                self.tracks = [p]
            elif p.is_dir():
                self.tracks = sorted(
                    f for f in p.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS
                )
        else:
            default_dir = Path(__file__).parent / "songs"
            if default_dir.is_dir():
                self.tracks = sorted(
                    f
                    for f in default_dir.iterdir()
                    if f.is_file() and f.suffix.lower() in AUDIO_EXTS
                )

    @property
    def has_tracks(self) -> bool:
        return len(self.tracks) > 0

    @property
    def current_name(self) -> str:
        if not self.tracks:
            return "External Audio"
        return self.tracks[self.index].stem[:22]

    def start(self) -> None:
        if not self.tracks or platform.system() != "Darwin":
            return
        self.stop()
        track = self.tracks[self.index]
        self._proc = subprocess.Popen(["afplay", str(track)])
        self.playing = True
        self.paused_by_user = False
        self.ducked = False
        print(f"[SONG] Playing: {track.name}")

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None
        self.playing = False
        self.ducked = False

    def toggle_play_pause(self) -> None:
        if not self.tracks or platform.system() != "Darwin":
            return
        if self._proc is None or self._proc.poll() is not None:
            self.start()
            return
        if self.paused_by_user:
            self._proc.send_signal(signal.SIGCONT)
            self.paused_by_user = False
            self.playing = True
            print("[SONG] Resumed")
        else:
            self._proc.send_signal(signal.SIGSTOP)
            self.paused_by_user = True
            self.playing = False
            print("[SONG] Paused")

    def next_track(self) -> None:
        if not self.tracks:
            return
        self.index = (self.index + 1) % len(self.tracks)
        self.start()

    def pause_for_speech(self) -> None:
        if (
            self._proc is not None
            and self._proc.poll() is None
            and not self.paused_by_user
            and not self.ducked
        ):
            self._proc.send_signal(signal.SIGSTOP)
            self.ducked = True

    def resume_after_speech(self) -> None:
        if (
            self._proc is not None
            and self._proc.poll() is None
            and self.ducked
            and not self.paused_by_user
        ):
            self._proc.send_signal(signal.SIGCONT)
            self.ducked = False

    def tick(self) -> None:
        # Auto-advance playlist when current song ends
        if self.playing and not self.paused_by_user and self._proc is not None:
            if self._proc.poll() is not None:
                self.next_track()


class VoiceSpeaker:
    """Speaks short alerts quickly without blocking or queuing stale phrases."""

    def __init__(
        self,
        rate: int = 240,
        music_player: MusicPlayer | None = None,
        spotify: SpotifyController | None = None,
    ) -> None:
        self.muted = False
        self.rate = rate
        self.music_player = music_player
        self.spotify = spotify
        self._proc: subprocess.Popen | None = None
        self._started_at = 0.0
        self._last_text = ""
        self._last_time = 0.0
        self._tts_busy = False
        self._tts_lock = threading.Lock()
        self._tts_event = threading.Event()
        self._pending_text: str | None = None
        self._tts_disabled = bool(os.getenv("RENDER"))
        self._worker_started = False

    def _ensure_worker(self) -> None:
        if self._worker_started or platform.system() == "Darwin" or self._tts_disabled:
            return
        self._worker_started = True
        threading.Thread(target=self._tts_worker, daemon=True).start()

    def _tts_worker(self) -> None:
        engine = None
        try:
            import pyttsx3

            engine = pyttsx3.init()
        except Exception as exc:
            print(f"[TTS DISABLED] {exc}")
            self._tts_disabled = True
            return

        while True:
            self._tts_event.wait()
            with self._tts_lock:
                text = self._pending_text
                self._pending_text = None
                self._tts_event.clear()
            if not text or self.muted:
                continue
            self._tts_busy = True
            try:
                engine.setProperty("rate", self.rate)
                engine.say(text)
                engine.runAndWait()
            except Exception as exc:
                print(f"[TTS WARNING] {exc}")
            finally:
                self._tts_busy = False
                if self.music_player:
                    self.music_player.resume_after_speech()
                if self.spotify:
                    self.spotify.unduck()

    def toggle_mute(self) -> bool:
        self.muted = not self.muted
        if self.muted:
            self.stop_current()
        return self.muted

    def stop_current(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            self._proc = None
        with self._tts_lock:
            self._pending_text = None
        if self.music_player:
            self.music_player.resume_after_speech()
        if self.spotify:
            self.spotify.unduck()

    def is_busy(self) -> bool:
        busy = (self._proc is not None and self._proc.poll() is None) or self._tts_busy
        if not busy:
            if self.music_player and self.music_player.ducked:
                self.music_player.resume_after_speech()
            if self.spotify and self.spotify.ducked:
                self.spotify.unduck()
        return busy

    def speak(self, text: str, urgent: bool = False, is_obstacle: bool = False) -> None:
        if self.muted or not text.strip():
            return

        now = time.monotonic()
        cooldown = 2.0 if is_obstacle else 4.5
        if text.lower() == self._last_text.lower() and not urgent and (now - self._last_time) < cooldown:
            return

        if self.is_busy():
            if urgent or is_obstacle or (now - self._started_at) >= 0.7:
                self.stop_current()
            else:
                return

        self._last_text = text
        self._last_time = now
        self._started_at = now
        print(f"[VOICE] {text}")

        if self.music_player:
            self.music_player.pause_for_speech()
        if self.spotify:
            self.spotify.duck()

        if platform.system() == "Darwin":
            self._proc = subprocess.Popen(["say", "-r", str(self.rate), text])
        else:
            self._ensure_worker()
            if self._tts_disabled:
                if self.music_player:
                    self.music_player.resume_after_speech()
                if self.spotify:
                    self.spotify.unduck()
                return
            with self._tts_lock:
                self._pending_text = text
                self._tts_event.set()


async def send_vibration(
    http_client: httpx.AsyncClient,
    esp32_ip: str,
    side: str,
    urgent: bool,
    use_esp32: bool,
) -> str:
    if side == "none":
        return "OFF"

    ms = 400 if urgent else 250
    if not use_esp32:
        return f"{side.upper()} ({ms}ms SIM)"

    try:
        resp = await http_client.get(
            f"http://{esp32_ip}/vibrate",
            params={"side": side, "ms": ms},
            timeout=1.0,
        )
        print(f"[ESP32 MOTORS] {side.upper()} -> {resp.text}")
        return f"{side.upper()} ({ms}ms)"
    except Exception as exc:
        print(f"[ESP32 ERROR] {exc}")
        return "ESP32 ERR"


def draw_boxes(frame, report: SceneReport | None):
    """Draw detected object bounding boxes and labels onto a frame."""
    if report is None:
        return frame
    h, w = frame.shape[:2]
    palette = [
        (0, 230, 120),
        (0, 200, 255),
        (255, 180, 0),
        (255, 110, 180),
        (130, 255, 130),
    ]
    for idx, obj in enumerate(report.objects):
        if len(obj.box_2d) != 4:
            continue
        ymin, xmin, ymax, xmax = obj.box_2d
        x1 = max(0, min(w - 1, int(xmin * w / 1000)))
        y1 = max(0, min(h - 1, int(ymin * h / 1000)))
        x2 = max(0, min(w - 1, int(xmax * w / 1000)))
        y2 = max(0, min(h - 1, int(ymax * h / 1000)))
        if x2 <= x1 or y2 <= y1:
            continue

        color = palette[idx % len(palette)]
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)

        label = obj.label
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        label_y = max(th + 8, y1)
        cv2.rectangle(
            frame,
            (x1, label_y - th - 8),
            (min(w, x1 + tw + 10), label_y),
            color,
            -1,
        )
        cv2.putText(
            frame,
            label,
            (x1 + 5, label_y - 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (15, 15, 15),
            2,
            cv2.LINE_AA,
        )
    return frame


def draw_detections_and_text(
    frame,
    report: SceneReport | None,
    motor_status: str,
    muted: bool,
    song_mode: bool,
    song_label: str,
    analyzing: bool,
    active_model: str = "",
    last_error: str = "",
):
    """Draw object bounding boxes + full wrapped live text overlay."""
    h, w = frame.shape[:2]

    mode_str = f"SONG MODE ({song_label})" if song_mode else "NORMAL MODE"
    voice_str = "MUTED" if muted else "VOICE ON"
    scan_str = "SCAN" if analyzing else "LIVE"

    cv2.rectangle(frame, (0, 0), (w, 34), (20, 20, 20), -1)
    cv2.putText(
        frame,
        f"{scan_str} | {mode_str} | {voice_str} | S:Song P:Play N:Next B:Prev M:Mute Q:Quit",
        (8, 23),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (100, 230, 255) if song_mode else (220, 220, 220),
        1,
        cv2.LINE_AA,
    )

    draw_boxes(frame, report)

    if last_error and report is None:
        seeing_text = f"API Error: {last_error}"
        action_text = "Retrying..."
    else:
        seeing_text = report.seeing if report else "Scanning..."
        action_text = report.action if report else "—"

    objects_list = (
        ", ".join(obj.label for obj in report.objects[:8])
        if report and report.objects
        else "none"
    )
    urgent = report.urgent if report else False
    has_obstacle = report.has_obstacle if report else False

    max_chars = max(40, int(w / 11))
    seeing_lines = textwrap.wrap(f"SEEING: {seeing_text}", width=max_chars)[:2]
    lines = seeing_lines + [
        f"DO: {action_text}   |   MOTORS: {motor_status}   |   {active_model}",
        f"OBJECTS: {objects_list}"[:max_chars],
    ]

    line_h = 26
    panel_h = 18 + len(lines) * line_h
    y_start = max(0, h - panel_h)

    overlay = frame.copy()
    cv2.rectangle(overlay, (0, y_start), (w, h), (12, 12, 12), -1)
    cv2.addWeighted(overlay, 0.80, frame, 0.20, 0, frame)

    for i, line in enumerate(lines):
        y = y_start + 26 + i * line_h
        if line.startswith("DO:"):
            color = (60, 90, 255) if (urgent or has_obstacle) else (0, 235, 130)
            thickness = 2
        elif line.startswith("OBJECTS:"):
            color = (180, 220, 255)
            thickness = 1
        else:
            color = (255, 255, 255)
            thickness = 1

        cv2.putText(
            frame,
            line,
            (14, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.58,
            color,
            thickness,
            cv2.LINE_AA,
        )

    return frame


def stream_vision_model(
    client: genai.Client,
    model: str,
    jpeg_bytes: bytes,
    on_early_text=None,
    with_boxes: bool = True,
    custom_prompt: str | None = None,
) -> SceneReport:
    """Stream compact vision response and trigger on_early_text ASAP."""
    prompt = custom_prompt or (STREAM_PROMPT if with_boxes else FAST_STREAM_PROMPT)
    use_minimal = model.startswith("gemini-3")
    cfg_kwargs = dict(temperature=0.0, max_output_tokens=120)
    if use_minimal:
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="MINIMAL")

    def _run_stream(cfg):
        buf = ""
        early_fired = False
        for chunk in client.models.generate_content_stream(
            model=model,
            contents=[
                types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                prompt,
            ],
            config=cfg,
        ):
            if not chunk.text:
                continue
            buf += chunk.text
            if not early_fired and "\n" in buf:
                lines = [ln.strip() for ln in buf.splitlines() if ln.strip()]
                has_see = any(ln.upper().startswith("SEE:") for ln in lines)
                has_do = any(ln.upper().startswith("DO:") for ln in lines)
                if has_see and has_do and buf.count("\n") >= 2:
                    early_fired = True
                    if on_early_text:
                        on_early_text(parse_stream_report(buf))
        return parse_stream_report(buf)

    try:
        return _run_stream(types.GenerateContentConfig(**cfg_kwargs))
    except Exception as exc:
        if use_minimal and "thinking level" in str(exc).lower():
            cfg_kwargs.pop("thinking_config", None)
            return _run_stream(types.GenerateContentConfig(**cfg_kwargs))
        raise


async def run_vision(
    use_esp32: bool,
    interval_sec: float,
    model_name: str,
    speech_rate: int,
    with_boxes: bool,
    song_mode: bool,
    music_path: str | None,
    use_spotify: bool,
    spotify_query: str | None,
) -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("Missing GEMINI_API_KEY in .env or environment.")

    esp32_ip = os.getenv("ESP32_IP", "192.168.4.1")
    source: str | int = f"http://{esp32_ip}:81/stream" if use_esp32 else 0

    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(
            f"Could not open camera ({source}). "
            "On macOS, enable Terminal in System Settings -> Privacy & Security -> Camera."
        )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=10000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )

    music_player = MusicPlayer(music_path)
    spotify = SpotifyController()

    if use_spotify or spotify_query:
        song_mode = True
        spotify.start(spotify_query)
    elif music_player.has_tracks:
        song_mode = True
        music_player.start()

    speaker = VoiceSpeaker(rate=speech_rate, music_player=music_player, spotify=spotify)

    models_to_try = [model_name] + [m for m in FALLBACK_MODELS if m != model_name]
    active_model = models_to_try[0]

    current_report: SceneReport | None = None
    motor_status = "OFF"
    last_error = ""
    last_scan = 0.0
    force_scan = True
    pending_task: asyncio.Task | None = None
    loop = asyncio.get_running_loop()

    print(
        f"[INFO] Active | Model: {active_model} | Mode: {'SONG' if song_mode else 'NORMAL'} | Source: {source}"
    )
    print("[INFO] Keys: S=Song Mode | P=Play/Pause | N=Next | B=Prev | M=Mute | SPACE=Scan | Q=Quit\n")

    def maybe_speak(report: SceneReport) -> None:
        if song_mode:
            # In Song Mode, ONLY speak when there is an obstacle so music isn't interrupted
            if report.has_obstacle:
                speaker.speak(report.spoken_text, urgent=report.urgent, is_obstacle=True)
        else:
            speaker.speak(report.spoken_text, urgent=report.urgent, is_obstacle=report.has_obstacle)

    def handle_early_report(partial: SceneReport) -> None:
        nonlocal current_report
        if current_report and not partial.objects:
            partial.objects = current_report.objects
        current_report = partial
        maybe_speak(partial)

    async def analyze_with_failover(jpeg_bytes: bytes) -> tuple[SceneReport, str]:
        nonlocal active_model
        ordered = [active_model] + [m for m in models_to_try if m != active_model]
        last_exc: Exception | None = None
        for candidate in ordered:
            try:
                report = await asyncio.to_thread(
                    stream_vision_model,
                    client,
                    candidate,
                    jpeg_bytes,
                    lambda rep: loop.call_soon_threadsafe(handle_early_report, rep),
                    with_boxes,
                )
                if candidate != active_model:
                    print(f"[INFO] Switched model: {active_model} -> {candidate}")
                    active_model = candidate
                return report, candidate
            except Exception as exc:
                last_exc = exc
                print(f"[WARN] {candidate} failed ({str(exc)[:110]}), trying next...")
        raise last_exc if last_exc else RuntimeError("All vision models failed")

    async with httpx.AsyncClient() as http_client:
        try:
            while True:
                speaker.is_busy()  # Resumes music/Spotify if speech finished
                music_player.tick()
                spotify.tick()

                ret, frame = cap.read()
                if not ret:
                    await asyncio.sleep(0.02)
                    continue

                if pending_task is not None and pending_task.done():
                    try:
                        report, _ = pending_task.result()
                        current_report = report
                        last_error = ""
                        motor_status = await send_vibration(
                            http_client,
                            esp32_ip,
                            report.vibration,
                            report.urgent,
                            use_esp32,
                        )
                        objs = ", ".join(o.label for o in report.objects) or "none"
                        print(
                            f"[SEEING] {report.seeing} | [DO] {report.action} | [OBJS] {objs}"
                        )
                        maybe_speak(report)
                    except Exception as exc:
                        last_error = str(exc)[:90]
                        print(f"[AI ERROR] {exc}")
                    finally:
                        pending_task = None

                song_label = (
                    spotify.current_name
                    if (spotify.enabled or not music_player.has_tracks)
                    else music_player.current_name
                )
                annotated = draw_detections_and_text(
                    frame.copy(),
                    current_report,
                    motor_status,
                    speaker.muted,
                    song_mode=song_mode,
                    song_label=song_label,
                    analyzing=(pending_task is not None),
                    active_model=active_model,
                    last_error=last_error,
                )
                cv2.imshow("BlindGlasses - Fast Vision & Song Mode", annotated)

                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                elif key == ord(" "):
                    force_scan = True
                elif key == ord("m"):
                    muted = speaker.toggle_mute()
                    print(f"[INFO] Voice {'MUTED' if muted else 'UNMUTED'}")
                elif key == ord("s"):
                    song_mode = not song_mode
                    if song_mode and not music_player.has_tracks:
                        spotify.enabled = True
                    print(f"[MODE] {'SONG MODE ON (only obstacles speak)' if song_mode else 'NORMAL MODE (speaks all detections)'}")
                elif key == ord("p"):
                    if music_player.has_tracks:
                        music_player.toggle_play_pause()
                    else:
                        spotify.toggle_play_pause()
                elif key == ord("n"):
                    if music_player.has_tracks:
                        music_player.next_track()
                    else:
                        spotify.next_track()
                elif key == ord("b"):
                    spotify.previous_track()

                now = time.monotonic()
                if pending_task is None and (force_scan or (now - last_scan >= interval_sec)):
                    force_scan = False
                    last_scan = now
                    resized = cv2.resize(frame, (320, 240))
                    ok, jpeg = cv2.imencode(
                        ".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 55]
                    )
                    if ok:
                        pending_task = asyncio.create_task(analyze_with_failover(jpeg.tobytes()))

                await asyncio.sleep(0.015)

        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            if pending_task is not None and not pending_task.done():
                pending_task.cancel()
            speaker.stop_current()
            music_player.stop()
            cap.release()
            cv2.destroyAllWindows()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Smart Blind Glasses - Fast Object Detection & Song Mode"
    )
    parser.add_argument(
        "--esp32",
        action="store_true",
        help="Use ESP32-CAM stream & real /vibrate endpoint",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=float(os.getenv("FRAME_INTERVAL_SEC", "0.2")),
        help="Delay between scans in seconds (default: 0.2)",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        help="Primary Gemini model (default: gemini-3.1-flash-lite)",
    )
    parser.add_argument(
        "--rate",
        type=int,
        default=240,
        help="Speech rate words per minute (default: 240)",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Skip bounding-box coordinates for maximum speed",
    )
    parser.add_argument(
        "--song-mode",
        action="store_true",
        help="Start in Song Mode (quiet for normal scenes; speaks only obstacles)",
    )
    parser.add_argument(
        "--music",
        default=None,
        help="Path to a local song file (.mp3/.wav/.m4a) or folder of songs",
    )
    parser.add_argument(
        "--spotify",
        action="store_true",
        help="Play/control Spotify app and enable Song Mode with volume ducking",
    )
    parser.add_argument(
        "--play",
        default=None,
        help="Spotify song name, spotify: URI, or Spotify link to play",
    )
    args = parser.parse_args()
    asyncio.run(
        run_vision(
            use_esp32=args.esp32,
            interval_sec=args.interval,
            model_name=args.model,
            speech_rate=args.rate,
            with_boxes=not args.fast,
            song_mode=args.song_mode,
            music_path=args.music,
            use_spotify=args.spotify,
            spotify_query=args.play,
        )
    )


if __name__ == "__main__":
    main()
