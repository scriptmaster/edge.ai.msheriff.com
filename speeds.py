"""Persistent aggregate latency only: never store prompts or generated text."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


class ModelSpeeds:
    def __init__(self, path, seed_path=None):
        self.path = Path(path).resolve()
        seed_path = seed_path or Path(__file__).with_name('model-speeds.json')
        self.seed = json.loads(Path(seed_path).read_text())['models']

    def snapshot(self):
        rows = {key: dict(value) for key, value in self.seed.items()}
        # Opening the report must not create or update runtime state.
        if self.path.exists():
            with sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True) as db:
                for label, count, total, minimum, maximum in db.execute(
                    'SELECT label, count, total_seconds, min_seconds, max_seconds '
                    'FROM model_speeds'
                ):
                    rows[label] = {'count': count, 'total_seconds': total,
                                   'min_seconds': minimum, 'max_seconds': maximum}
        return {
            label: {**row, 'avg_seconds': row['total_seconds'] / row['count'],
                    'live_count': row['count'] - self.seed.get(label, {}).get('count', 0)}
            for label, row in rows.items()
        }

    def record(self, label, seconds):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                db.execute('''CREATE TABLE IF NOT EXISTS model_speeds (
                    label TEXT PRIMARY KEY, count INTEGER NOT NULL,
                    total_seconds REAL NOT NULL, min_seconds REAL NOT NULL,
                    max_seconds REAL NOT NULL, updated_at TEXT
                )''')
                db.executemany(
                    'INSERT OR IGNORE INTO model_speeds VALUES (?, ?, ?, ?, ?, NULL)',
                    [(key, row['count'], row['total_seconds'], row['min_seconds'],
                      row['max_seconds']) for key, row in self.seed.items()],
                )
                db.execute('''INSERT INTO model_speeds VALUES (?, 1, ?, ?, ?, ?)
                    ON CONFLICT(label) DO UPDATE SET count=count+1,
                    total_seconds=total_seconds+excluded.total_seconds,
                    min_seconds=MIN(min_seconds, excluded.min_seconds),
                    max_seconds=MAX(max_seconds, excluded.max_seconds),
                    updated_at=excluded.updated_at''',
                    (label, seconds, seconds, seconds,
                     datetime.now(timezone.utc).isoformat()))
            self.path.chmod(0o600)
        finally:
            db.close()
