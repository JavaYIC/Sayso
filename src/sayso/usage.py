"""Daily local usage counts. The database contains no audio or transcript data."""

from collections import Counter
from contextlib import closing
from datetime import date
import os
from pathlib import Path
import sqlite3
from threading import Lock


MODES = ("dictate", "compare", "translate", "ask")
CREATE_TABLE = """CREATE TABLE IF NOT EXISTS daily_usage (
    day TEXT NOT NULL,
    mode TEXT NOT NULL,
    uses INTEGER NOT NULL,
    PRIMARY KEY (day, mode)
) WITHOUT ROWID"""


class UsageStore:
    def __init__(self, fixture=False):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        self.path = local / "Shenggao" / "usage.sqlite3"
        self.demo = Counter() if fixture else None
        self.lock = Lock()
        self.speech = [0, 0.0]

    def record(self, mode, chars=0, seconds=0.0):
        if mode not in MODES:
            raise ValueError("Unknown usage mode")
        day = date.today().isoformat()
        if self.demo is not None:
            with self.lock:
                self.demo[day, mode] += 1
                self.speech[0] += chars
                self.speech[1] += seconds
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                db.execute(CREATE_TABLE)
                if seconds > 0:
                    db.execute("CREATE TABLE IF NOT EXISTS speech_totals (id INTEGER PRIMARY KEY, chars INTEGER, seconds REAL)")
                    db.execute("INSERT INTO speech_totals VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET chars=chars+excluded.chars, seconds=seconds+excluded.seconds", (chars, seconds))
                db.execute("""INSERT INTO daily_usage(day, mode, uses) VALUES (?, ?, 1)
                    ON CONFLICT(day, mode) DO UPDATE SET uses = uses + 1""", (day, mode))
            return True
        except (OSError, sqlite3.Error):
            # The completed transcription can still be delivered if the disk is unavailable.
            return False

    def snapshot(self):
        result = {"today": date.today().isoformat(), "days": {}, "speech": {"chars": 0, "seconds": 0}}
        if self.demo is not None:
            with self.lock:
                result["speech"] = dict(zip(("chars","seconds"),self.speech))
                rows = [(day, mode, count) for (day, mode), count in self.demo.items()]
        else:
            try:
                if not self.path.exists():
                    return result
                with closing(sqlite3.connect(self.path, timeout=2)) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='speech_totals'").fetchone():
                        totals = db.execute("SELECT chars,seconds FROM speech_totals WHERE id=1").fetchone()
                        if totals: result["speech"] = dict(zip(("chars","seconds"),totals))
                    rows = db.execute("SELECT day, mode, uses FROM daily_usage").fetchall()
            except (OSError, sqlite3.Error):
                result["error"] = True
                return result
        for day, mode, count in rows:
            result["days"].setdefault(day, {})[mode] = count
        return result
