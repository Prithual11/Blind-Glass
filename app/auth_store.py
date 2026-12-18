"""
User authentication and cross-device profile sync for evo11.

Supports three storage backends automatically:
  1. PostgreSQL via DATABASE_URL (Render Postgres / Supabase Postgres)
  2. Supabase REST API via SUPABASE_URL + SUPABASE_KEY (zero binary deps)
  3. Local SQLite (evo11.db) fallback for local machines & dev
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

USER_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_username(raw: str) -> str:
    return raw.strip().lower()


def _safe_user_id(username: str) -> str:
    return hashlib.sha256(username.encode("utf-8")).hexdigest()[:24]


class AuthStore:
    """Thread-safe user registry, session manager, and profile sync store."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.secret_path = self.data_dir / ".session_secret"
        self.db_path = self.data_dir / "evo11.db"
        self.lock = threading.Lock()
        self._secret = self._load_or_create_secret()

        self._database_url = os.getenv("DATABASE_URL", "").strip()
        self._supabase_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
        self._supabase_key = (
            os.getenv("SUPABASE_SERVICE_KEY", "") or os.getenv("SUPABASE_KEY", "")
        ).strip()

        self._pg_mod = None
        self.backend = "sqlite"
        self._init_backend()

    def _load_or_create_secret(self) -> bytes:
        env_secret = os.getenv("EVO11_SESSION_SECRET", "").strip()
        if env_secret:
            return env_secret.encode("utf-8")
        if self.secret_path.is_file():
            return self.secret_path.read_bytes().strip()
        secret = secrets.token_hex(32).encode("ascii")
        self.secret_path.write_bytes(secret)
        return secret

    def _init_backend(self) -> None:
        if self._database_url:
            for mod_name in ("psycopg", "psycopg2"):
                try:
                    mod = __import__(mod_name)
                    conn = mod.connect(self._database_url)
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            CREATE TABLE IF NOT EXISTS evo11_users (
                                username TEXT PRIMARY KEY,
                                uid TEXT NOT NULL,
                                salt TEXT NOT NULL,
                                hash TEXT NOT NULL,
                                created_at BIGINT NOT NULL
                            );
                            CREATE TABLE IF NOT EXISTS evo11_profiles (
                                uid TEXT PRIMARY KEY,
                                data TEXT NOT NULL,
                                updated_at BIGINT NOT NULL
                            );
                            """
                        )
                    conn.commit()
                    conn.close()
                    self._pg_mod = mod
                    self.backend = "postgres"
                    print("[evo11] AuthStore using PostgreSQL persistence")
                    return
                except Exception as exc:
                    print(f"[evo11] Postgres init ({mod_name}) skipped: {exc}")

        if self._supabase_url and self._supabase_key:
            self.backend = "supabase"
            print("[evo11] AuthStore using Supabase REST persistence")
            return

        # Local SQLite fallback
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS evo11_users (
                    username TEXT PRIMARY KEY,
                    uid TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    hash TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS evo11_profiles (
                    uid TEXT PRIMARY KEY,
                    data TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            conn.commit()
        self.backend = "sqlite"

    # --- Low-level DB operations ---

    def _sb_request(self, method: str, path: str, payload: dict | None = None) -> list | dict | None:
        url = f"{self._supabase_url}/rest/v1/{path}"
        headers = {
            "apikey": self._supabase_key,
            "Authorization": f"Bearer {self._supabase_key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=representation",
        }
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None

    def _get_user(self, uname: str) -> dict | None:
        if self.backend == "postgres" and self._pg_mod is not None:
            conn = self._pg_mod.connect(self._database_url)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT uid, username, salt, hash, created_at FROM evo11_users WHERE username = %s",
                        (uname,),
                    )
                    row = cur.fetchone()
                    if row:
                        return {
                            "uid": row[0],
                            "username": row[1],
                            "salt": row[2],
                            "hash": row[3],
                            "created_at": row[4],
                        }
                return None
            finally:
                conn.close()

        if self.backend == "supabase":
            q = urllib.parse.quote(uname, safe="")
            rows = self._sb_request("GET", f"evo11_users?username=eq.{q}&select=*")
            if isinstance(rows, list) and rows:
                return rows[0]
            return None

        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT uid, username, salt, hash, created_at FROM evo11_users WHERE username = ?",
                (uname,),
            ).fetchone()
            if row:
                return {
                    "uid": row[0],
                    "username": row[1],
                    "salt": row[2],
                    "hash": row[3],
                    "created_at": row[4],
                }
        return None

    def _insert_user(self, user_rec: dict) -> None:
        if self.backend == "postgres" and self._pg_mod is not None:
            conn = self._pg_mod.connect(self._database_url)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO evo11_users (username, uid, salt, hash, created_at) VALUES (%s, %s, %s, %s, %s)",
                        (
                            user_rec["username"],
                            user_rec["uid"],
                            user_rec["salt"],
                            user_rec["hash"],
                            user_rec["created_at"],
                        ),
                    )
                conn.commit()
                return
            finally:
                conn.close()

        if self.backend == "supabase":
            self._sb_request("POST", "evo11_users", user_rec)
            return

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO evo11_users (username, uid, salt, hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    user_rec["username"],
                    user_rec["uid"],
                    user_rec["salt"],
                    user_rec["hash"],
                    user_rec["created_at"],
                ),
            )
            conn.commit()

    @staticmethod
    def _hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return salt.hex(), dk.hex()

    def register(self, username: str, password: str) -> tuple[bool, str, dict | None]:
        uname = _normalize_username(username)
        if not (USER_RE.match(uname) or EMAIL_RE.match(uname)):
            return False, "Enter a valid username (3-32 chars) or email.", None
        if len(password) < 6:
            return False, "Password must be at least 6 characters.", None

        with self.lock:
            if self._get_user(uname):
                return False, "Account already exists. Try signing in.", None
            salt_hex, pw_hash = self._hash_password(password)
            uid = _safe_user_id(uname)
            user_rec = {
                "uid": uid,
                "username": uname,
                "salt": salt_hex,
                "hash": pw_hash,
                "created_at": int(time.time()),
            }
            self._insert_user(user_rec)
            return True, "Account created and signed in!", {"uid": uid, "username": uname}

    def authenticate(self, username: str, password: str) -> tuple[bool, str, dict | None]:
        uname = _normalize_username(username)
        with self.lock:
            rec = self._get_user(uname)
            if not rec:
                return False, "Account not found.", None
            _, candidate = self._hash_password(password, rec["salt"])
            if not hmac.compare_digest(candidate, rec["hash"]):
                return False, "Incorrect password.", None
            return True, "Signed in!", {"uid": rec["uid"], "username": rec["username"]}

    def issue_token(self, user: dict) -> str:
        exp = int(time.time()) + 30 * 24 * 3600
        payload = f"{user['uid']}:{user['username']}:{exp}"
        sig = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}:{sig}"

    def verify_token(self, token: str | None) -> dict | None:
        if not token:
            return None
        parts = token.strip().split(":")
        if len(parts) != 4:
            return None
        uid, uname, exp_str, sig = parts
        try:
            exp = int(exp_str)
        except ValueError:
            return None
        if exp < int(time.time()):
            return None
        payload = f"{uid}:{uname}:{exp_str}"
        expected = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        with self.lock:
            rec = self._get_user(uname)
            if not rec or rec["uid"] != uid:
                return None
        return {"uid": uid, "username": uname}

    def load_profile(self, uid: str) -> dict:
        raw_data = None
        if self.backend == "postgres" and self._pg_mod is not None:
            conn = self._pg_mod.connect(self._database_url)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT data FROM evo11_profiles WHERE uid = %s", (uid,))
                    row = cur.fetchone()
                    if row:
                        raw_data = row[0]
            finally:
                conn.close()
        elif self.backend == "supabase":
            q = urllib.parse.quote(uid, safe="")
            rows = self._sb_request("GET", f"evo11_profiles?uid=eq.{q}&select=data")
            if isinstance(rows, list) and rows:
                raw_data = rows[0].get("data")
        else:
            with closing(sqlite3.connect(self.db_path)) as conn:
                row = conn.execute("SELECT data FROM evo11_profiles WHERE uid = ?", (uid,)).fetchone()
                if row:
                    raw_data = row[0]

        if raw_data:
            try:
                data = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                if isinstance(data, dict):
                    return {
                        "faces": data.get("faces", {}),
                        "music": data.get("music", {}),
                        "settings": data.get("settings", {}),
                        "updated_at": data.get("updated_at", 0),
                    }
            except Exception:
                pass
        return {"faces": {}, "music": {}, "settings": {}, "updated_at": 0}

    def save_profile(self, uid: str, incoming: dict) -> dict:
        with self.lock:
            cur = self.load_profile(uid)
            if isinstance(incoming.get("faces"), dict):
                merged_faces = dict(cur.get("faces", {}))
                for name, entry in incoming["faces"].items():
                    if entry is None:
                        merged_faces.pop(name, None)
                    elif isinstance(entry, dict):
                        merged_faces[str(name)[:32]] = entry
                cur["faces"] = merged_faces
            if isinstance(incoming.get("music"), dict):
                cur["music"] = {**cur.get("music", {}), **incoming["music"]}
            if isinstance(incoming.get("settings"), dict):
                cur["settings"] = {**cur.get("settings", {}), **incoming["settings"]}
            now_ts = int(time.time())
            cur["updated_at"] = now_ts
            serialized = json.dumps(cur)

            if self.backend == "postgres" and self._pg_mod is not None:
                conn = self._pg_mod.connect(self._database_url)
                try:
                    with conn.cursor() as c:
                        c.execute(
                            """
                            INSERT INTO evo11_profiles (uid, data, updated_at)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (uid) DO UPDATE SET data = EXCLUDED.data, updated_at = EXCLUDED.updated_at
                            """,
                            (uid, serialized, now_ts),
                        )
                    conn.commit()
                finally:
                    conn.close()
            elif self.backend == "supabase":
                self._sb_request("POST", "evo11_profiles", {"uid": uid, "data": serialized, "updated_at": now_ts})
            else:
                with closing(sqlite3.connect(self.db_path)) as conn:
                    conn.execute(
                        """
                        INSERT INTO evo11_profiles (uid, data, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(uid) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at
                        """,
                        (uid, serialized, now_ts),
                    )
                    conn.commit()
            return cur
