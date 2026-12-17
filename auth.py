"""Small, persistent OTP and session store. Credentials never enter logs."""
import hashlib
import hmac
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ADMIN_EMAIL = "msheriffusa@gmail.com"
OTP_SECONDS = 600
SESSION_SECONDS = 8 * 60 * 60


class AuthError(Exception):
    def __init__(self, message, status=400, retry_after=0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class AuthStore:
    def __init__(self, path, secret, clock=time.time):
        if len(secret) < 32:
            raise ValueError("EDGE_AUTH_SECRET must contain at least 32 characters")
        self.path = Path(path)
        self.secret = secret.encode()
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS challenges (
                    id TEXT PRIMARY KEY, digest TEXT NOT NULL,
                    expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    digest TEXT PRIMARY KEY, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS limits (
                    name TEXT NOT NULL, bucket INTEGER NOT NULL,
                    count INTEGER NOT NULL, expires REAL NOT NULL,
                    PRIMARY KEY (name, bucket)
                );
            """)
        self.path.chmod(0o600)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    def digest(self, value):
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def limit(self, name, rules):
        """Persistent fixed-window limits, atomically applied across threads."""
        now = self.clock()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM limits WHERE expires <= ?", (now,))
            for seconds, maximum in rules:
                bucket = int(now // seconds)
                key = f"{name}:{seconds}"
                row = db.execute(
                    "SELECT count FROM limits WHERE name = ? AND bucket = ?",
                    (key, bucket),
                ).fetchone()
                if row and row[0] >= maximum:
                    retry = max(1, int((bucket + 1) * seconds - now) + 1)
                    raise AuthError("Too many requests. Try again later.", 429, retry)
            for seconds, _ in rules:
                bucket = int(now // seconds)
                db.execute(
                    "INSERT INTO limits VALUES (?, ?, 1, ?) "
                    "ON CONFLICT(name, bucket) DO UPDATE SET count=count+1",
                    (f"{name}:{seconds}", bucket, (bucket + 1) * seconds),
                )

    def new_challenge(self):
        self.limit("otp-send", [(60, 1), (3600, 5), (86400, 10)])
        handle = secrets.token_urlsafe(32)
        code = f"{secrets.randbelow(1_000_000):06d}"
        now = self.clock()
        with self.connection() as db:
            db.execute("DELETE FROM challenges WHERE expires <= ?", (now,))
            db.execute(
                "INSERT INTO challenges (id, digest, expires) VALUES (?, ?, ?)",
                (handle, self.digest(f"otp:{handle}:{code}"), now + OTP_SECONDS),
            )
        return handle, code

    def discard_challenge(self, handle):
        with self.connection() as db:
            db.execute("DELETE FROM challenges WHERE id = ?", (handle,))

    def verify(self, handle, code):
        self.limit("otp-verify", [(60, 10), (3600, 40)])
        token = None
        now = self.clock()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT digest, expires, attempts FROM challenges WHERE id = ?",
                (handle,),
            ).fetchone()
            valid = bool(
                row and row[1] > now and row[2] < 5
                and hmac.compare_digest(
                    row[0], self.digest(f"otp:{handle}:{code}")
                )
            )
            if valid:
                db.execute("DELETE FROM challenges WHERE id = ?", (handle,))
                db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
                token = secrets.token_urlsafe(48)
                db.execute(
                    "INSERT INTO sessions VALUES (?, ?)",
                    (self.digest(f"session:{token}"), now + SESSION_SECONDS),
                )
            elif row:
                db.execute(
                    "UPDATE challenges SET attempts=attempts+1 WHERE id = ?",
                    (handle,),
                )
        if not token:
            raise AuthError("Invalid or expired code.", 401)
        return token

    def session(self, token):
        if not token or len(token) > 128:
            return None
        with self.connection() as db:
            row = db.execute(
                "SELECT expires FROM sessions WHERE digest = ? AND expires > ?",
                (self.digest(f"session:{token}"), self.clock()),
            ).fetchone()
        if not row:
            return None
        return {
            "email": ADMIN_EMAIL,
            "csrf": self.digest(f"csrf:{token}"),
            "expires_at": row[0],
        }

    def logout(self, token):
        with self.connection() as db:
            db.execute(
                "DELETE FROM sessions WHERE digest = ?",
                (self.digest(f"session:{token}"),),
            )
