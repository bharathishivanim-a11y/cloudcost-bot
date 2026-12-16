"""Small SQLite database: who gets digests, what was decided on each finding,
and an audit log of every fix (who approved it, backup id, result)."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone


def _now():
    return datetime.now(timezone.utc)


class Store:
    def __init__(self, path: str = "costagent.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                target TEXT PRIMARY KEY,      -- Slack channel id (team) or user id (individual)
                kind TEXT NOT NULL,           -- team | individual
                added_by TEXT, added_at TEXT);
            CREATE TABLE IF NOT EXISTS decisions (
                finding_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,         -- approved | fixed | failed | snoozed | ignored
                by_user TEXT, at TEXT, snooze_until TEXT);
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                at TEXT, user TEXT, action TEXT, finding_id TEXT, resource_id TEXT, details TEXT);
            """)
            self.db.commit()

    # ----- subscriptions (team channels and individual DMs) -----
    def subscribe(self, target, kind, user):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO subscriptions VALUES (?,?,?,?)",
                            (target, kind, user, _now().isoformat()))
            self.db.commit()

    def unsubscribe(self, target):
        with self.lock:
            self.db.execute("DELETE FROM subscriptions WHERE target=?", (target,))
            self.db.commit()

    def subscriptions(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM subscriptions")]

    # ----- decisions on findings -----
    def set_decision(self, finding_id, status, user, snooze_days=None):
        until = (_now() + timedelta(days=snooze_days)).isoformat() if snooze_days else None
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?)",
                            (finding_id, status, user, _now().isoformat(), until))
            self.db.commit()

    def decision(self, finding_id):
        r = self.db.execute("SELECT * FROM decisions WHERE finding_id=?", (finding_id,)).fetchone()
        return dict(r) if r else None

    def is_hidden(self, finding_id) -> bool:
        """Hide findings that are fixed, ignored, or snoozed (until the snooze ends)."""
        d = self.decision(finding_id)
        if not d:
            return False
        if d["status"] == "snoozed":
            return datetime.fromisoformat(d["snooze_until"]) > _now()
        return d["status"] in ("fixed", "ignored", "approved")

    # ----- audit log -----
    def log(self, user, action, finding_id="", resource_id="", **details):
        with self.lock:
            self.db.execute("INSERT INTO audit_log (at,user,action,finding_id,resource_id,details) VALUES (?,?,?,?,?,?)",
                            (_now().isoformat(), user, action, finding_id, resource_id, json.dumps(details)))
            self.db.commit()

    def audit(self, limit=50):
        return [dict(r) for r in self.db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))]
