"""
High-Accuracy Familiar People Recognizer for evo11.

Uses MTCNN (face detection & alignment) + InceptionResnetV1 (VGGFace2 512-D embeddings)
from facenet-pytorch when available, with a lightweight OpenCV fallback if PyTorch
is disabled on low-memory cloud instances.
"""

import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np


def _fallback_embedding(gray_face: np.ndarray) -> list[float]:
    resized = cv2.resize(gray_face, (64, 64), interpolation=cv2.INTER_AREA)
    eq = cv2.equalizeHist(resized).astype(np.float32) / 255.0
    small = cv2.resize(eq, (16, 16), interpolation=cv2.INTER_AREA).flatten()
    small = small - np.mean(small)
    gx = cv2.Sobel(eq, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(eq, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.resize(np.sqrt(gx * gx + gy * gy), (16, 16), interpolation=cv2.INTER_AREA).flatten()
    vec = np.concatenate([small, mag * 0.8])
    norm = float(np.linalg.norm(vec))
    return (vec / norm).tolist() if norm > 1e-6 else vec.tolist()


class PeopleRecognizer:
    """Thread-safe store and matcher for familiar people near the glass owner."""

    def __init__(self, storage_dir: Path, threshold: float = 0.62) -> None:
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.storage_dir / "people_v2.json"
        self.threshold = threshold
        self.lock = threading.Lock()
        self._model_lock = threading.Lock()
        self._last_announced: dict[str, float] = {}

        self._mtcnn = None
        self._resnet = None
        self._torch = None
        self._facenet_ready = False
        self._facenet_failed = False

        self._people: dict[str, list[list[float]]] = {}
        self._load()
        threading.Thread(target=self._load_facenet_bg, daemon=True).start()

    def _load_facenet_bg(self) -> None:
        try:
            import torch
            from facenet_pytorch import InceptionResnetV1, MTCNN

            device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
            mtcnn = MTCNN(
                image_size=160,
                margin=20,
                min_face_size=36,
                thresholds=[0.6, 0.7, 0.7],
                keep_all=True,
                device=device,
            )
            resnet = InceptionResnetV1(pretrained="vggface2").eval().to(device)
            with self._model_lock:
                self._torch = torch
                self._mtcnn = mtcnn
                self._resnet = resnet
                self._facenet_ready = True
            print("[evo11] FaceNet (MTCNN + InceptionResnetV1) ready")
        except Exception as exc:
            self._facenet_failed = True
            print(f"[evo11] FaceNet unavailable, using fallback: {exc}")

    def _ensure_facenet(self, timeout_sec: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout_sec
        while not self._facenet_ready and not self._facenet_failed and time.monotonic() < deadline:
            time.sleep(0.1)
        return self._facenet_ready

    def _load(self) -> None:
        if not self.db_path.is_file():
            return
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._people = {
                    str(k): [list(map(float, emb)) for emb in v]
                    for k, v in data.items()
                    if isinstance(v, list) and v
                }
        except Exception:
            self._people = {}

    def _save(self) -> None:
        self.db_path.write_text(json.dumps(self._people), encoding="utf-8")

    def list_people(self) -> list[dict]:
        with self.lock:
            return [
                {"name": name, "samples": len(embs)}
                for name, embs in sorted(self._people.items())
            ]

    def delete_person(self, name: str) -> bool:
        clean = name.strip()
        with self.lock:
            if clean in self._people:
                del self._people[clean]
                self._save()
                return True
        return False

    def _extract_facenet(self, rgb: np.ndarray) -> list[tuple[list[int], np.ndarray]]:
        """Return list of ([x1, y1, x2, y2], normalized_512d_embedding)."""
        if not self._facenet_ready or self._mtcnn is None or self._resnet is None or self._torch is None:
            return []

        from PIL import Image

        pil_img = Image.fromarray(rgb)
        with self._model_lock:
            boxes, probs = self._mtcnn.detect(pil_img)
            if boxes is None or len(boxes) == 0:
                return []
            aligned = self._mtcnn(pil_img)
            if aligned is None:
                return []
            if aligned.ndim == 3:
                aligned = aligned.unsqueeze(0)
            with self._torch.no_grad():
                embs = self._resnet(aligned.to(next(self._resnet.parameters()).device)).cpu().numpy()

        out: list[tuple[list[int], np.ndarray]] = []
        for idx, box in enumerate(boxes):
            if idx >= len(embs):
                break
            prob = float(probs[idx]) if probs is not None and probs[idx] is not None else 1.0
            if prob < 0.85:
                continue
            vec = embs[idx].astype(np.float32)
            norm = float(np.linalg.norm(vec))
            if norm > 1e-6:
                vec = vec / norm
            x1, y1, x2, y2 = [int(v) for v in box]
            out.append(([x1, y1, x2, y2], vec))
        return out

    def enroll_person(self, name: str, image_bytes: bytes) -> tuple[bool, str]:
        clean = name.strip()[:32]
        if not clean:
            return False, "Name is required."

        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return False, "Could not decode image."

        if self._ensure_facenet():
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            faces = self._extract_facenet(rgb)
            if not faces:
                return False, "No clear face detected. Please look at the camera in good light."
            # Pick the largest face
            _, best_vec = max(faces, key=lambda item: (item[0][2] - item[0][0]) * (item[0][3] - item[0][1]))
            emb = best_vec.tolist()
            note = "FaceNet face detected"
        else:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            fh, fw = gray.shape[:2]
            crop = gray[int(fh * 0.15) : int(fh * 0.75), int(fw * 0.25) : int(fw * 0.75)]
            emb = _fallback_embedding(crop)
            note = "fallback crop"

        with self.lock:
            samples = self._people.setdefault(clean, [])
            samples.append(emb)
            if len(samples) > 6:
                self._people[clean] = samples[-6:]
            self._save()
        return True, f"Saved {clean} ({note})."

    def _match_embedding(self, emb: np.ndarray, snapshot: dict[str, list[np.ndarray]]) -> tuple[str, float]:
        best_name = "Unknown person"
        best_score = 0.0
        for name, ref_embs in snapshot.items():
            # Average of top-2 closest samples reduces single-frame noise
            scores = sorted((float(np.dot(emb, ref)) for ref in ref_embs if len(ref) == len(emb)), reverse=True)
            if not scores:
                continue
            score = sum(scores[:2]) / min(2, len(scores))
            if score > best_score:
                best_score = score
                best_name = name
        matched = best_name if best_score >= self.threshold else "Unknown person"
        return matched, best_score

    def recognize_in_frame(
        self,
        frame: np.ndarray,
        person_boxes_norm: list[list[int]] | None = None,
    ) -> list[dict]:
        """
        Detect faces (scoped to YOLO person boxes when available) and match enrolled people.
        """
        with self.lock:
            if not self._people:
                return []
            snapshot = {k: [np.array(e, dtype=np.float32) for e in v] for k, v in self._people.items()}

        fh, fw = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results: list[dict] = []

        if self._facenet_ready:
            if person_boxes_norm:
                for box in person_boxes_norm:
                    if len(box) != 4:
                        continue
                    ymin, xmin, ymax, xmax = box
                    x1 = max(0, int(xmin * fw / 1000) - 10)
                    y1 = max(0, int(ymin * fh / 1000) - 10)
                    x2 = min(fw, int(xmax * fw / 1000) + 10)
                    y2 = min(fh, int(ymax * fh / 1000))
                    y2_head = y1 + max(60, int((y2 - y1) * 0.6))
                    if x2 - x1 < 40 or y2_head - y1 < 40:
                        continue
                    faces = self._extract_facenet(rgb[y1:y2_head, x1:x2])
                    for (fx1, fy1, fx2, fy2), emb in faces:
                        matched, score = self._match_embedding(emb, snapshot)
                        ax1, ay1, ax2, ay2 = x1 + fx1, y1 + fy1, x1 + fx2, y1 + fy2
                        cx = (ax1 + ax2) / 2.0 / max(1, fw)
                        pos = "on your left" if cx < 0.36 else ("on your right" if cx > 0.64 else "ahead")
                        results.append(
                            {
                                "name": matched,
                                "known": matched != "Unknown person",
                                "score": round(score, 3),
                                "position": pos,
                                "box_2d": [
                                    int(max(0, ay1 * 1000 / max(1, fh))),
                                    int(max(0, ax1 * 1000 / max(1, fw))),
                                    int(min(1000, ay2 * 1000 / max(1, fh))),
                                    int(min(1000, ax2 * 1000 / max(1, fw))),
                                ],
                            }
                        )
            else:
                faces = self._extract_facenet(rgb)
                for (ax1, ay1, ax2, ay2), emb in faces:
                    matched, score = self._match_embedding(emb, snapshot)
                    cx = (ax1 + ax2) / 2.0 / max(1, fw)
                    pos = "on your left" if cx < 0.36 else ("on your right" if cx > 0.64 else "ahead")
                    results.append(
                        {
                            "name": matched,
                            "known": matched != "Unknown person",
                            "score": round(score, 3),
                            "position": pos,
                            "box_2d": [
                                int(max(0, ay1 * 1000 / max(1, fh))),
                                int(max(0, ax1 * 1000 / max(1, fw))),
                                int(min(1000, ay2 * 1000 / max(1, fh))),
                                int(min(1000, ax2 * 1000 / max(1, fw))),
                            ],
                        }
                    )
        return results

    def should_announce(self, name: str, cooldown_sec: float = 15.0) -> bool:
        now = time.monotonic()
        with self.lock:
            last = self._last_announced.get(name, 0.0)
            if (now - last) >= cooldown_sec:
                self._last_announced[name] = now
                return True
        return False
