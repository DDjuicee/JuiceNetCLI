"""Persist only bounded event metadata, never CLI arguments or transcripts."""
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .errors import Error


class Journal:
    def __init__(self, path: Path | None = None):
        try:
            if path:
                path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.db = sqlite3.connect(path or ":memory:", timeout=2)
            self.db.execute("""CREATE TABLE IF NOT EXISTS events(
                at TEXT, session TEXT, vendor TEXT, mode TEXT, event TEXT, resource TEXT,
                risk TEXT, result TEXT, correlation TEXT)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS devices(
                address TEXT PRIMARY KEY, vendor TEXT, last_seen TEXT)""")
        except (sqlite3.Error, OSError) as exc:
            raise Error("E7004") from exc

    def record(self, session: str, vendor: str, mode: str, event: str,
               resource="", risk="", result="", correlation="") -> None:
        try:
            with self.db:
                self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?)",
                                (datetime.now(UTC).isoformat(), session, vendor, mode,
                                 event, resource, risk, result, correlation))
        except sqlite3.Error as exc:
            raise Error("E7004") from exc

    def register(self, host: str, vendor: str) -> None:
        try:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO devices VALUES(?,?,?)",
                                (host, vendor, datetime.now(UTC).isoformat()))
        except sqlite3.Error as exc:
            raise Error("E7004") from exc

    def _read(self, sql: str, params: tuple[str, ...] = ()) -> str:
        try:
            return "\n".join("  ".join(row) for row in self.db.execute(sql, params)) or "∅"
        except sqlite3.Error as exc:
            raise Error("E7004") from exc

    def devices(self) -> str:
        return self._read("SELECT address,vendor,last_seen FROM devices ORDER BY last_seen DESC")

    def recent(self, session: str) -> str:
        return self._read(
            "SELECT at,event,resource,risk,result,correlation FROM events WHERE session=? "
            "ORDER BY rowid DESC LIMIT 25", (session,))

    def close(self) -> None:
        self.db.close()
