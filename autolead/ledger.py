"""A local record of submissions, so that a later run does not send again.

A submission is RESERVED before anything is sent. Afterwards it becomes
"confirmed" or "unconfirmed". It is released only if nothing was sent at all.
Anything still on record blocks the same inquiry. If the record cannot be read
or written, nothing is sent.

Duplicate key: test session + contact email + target, where the target is both
(a) the dealership start page and (b) the address the form sends to. A match on
either one counts. Only hashes are stored, never contact details.
"""

import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit

from autolead.models import Blocked
from autolead.safety import parse_origin
from autolead.trace import utc_now

# Fixed to the project folder, so running from another folder cannot skip it.
DEFAULT_PATH = Path(__file__).resolve().parent.parent / ".autolead" / "ledger.db"

SESSION_NAME = re.compile(r"[A-Za-z0-9._\-]{1,40}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    session TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'confirmed', 'unconfirmed')),
    updated_at TEXT NOT NULL
)
"""


class Duplicate(Blocked):
    def __init__(self, previous_state: str, previous_execution_id: str):
        super().__init__("duplicate_submission_prevented")
        self.previous_state = previous_state
        self.previous_execution_id = previous_execution_id


def canonical_target(url: str) -> str:
    """One spelling per address: no query, no trailing slash, localhost = 127.0.0.1."""
    origin = parse_origin(url)
    host = "127.0.0.1" if origin.host == "localhost" else origin.host
    path = unquote(urlsplit(url).path).rstrip("/") or "/"
    return f"{origin.scheme}://{host}:{origin.port}{path}"


def duplicate_keys(session: str, email: str, start_url: str, destination: str) -> list[str]:
    keys = []
    for kind, url in (("start", start_url), ("destination", destination)):
        text = "\n".join(["v1", session, email.strip().lower(), kind, canonical_target(url)])
        keys.append(hashlib.sha256(text.encode()).hexdigest())
    return keys


class Ledger:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or DEFAULT_PATH)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: transactions are started and ended explicitly.
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            connection.execute(SCHEMA)
        except sqlite3.Error:
            connection.close()
            raise
        return connection

    def reserve(self, keys: list[str], execution_id: str, session: str) -> None:
        """Claim all keys at once, or raise Duplicate. Safe between processes."""
        marks = ",".join("?" * len(keys))
        try:
            with closing(self._connect()) as connection:
                # Takes the write lock now, so two runs cannot both find nothing.
                connection.execute("BEGIN IMMEDIATE")
                found = connection.execute(
                    f"SELECT state, execution_id FROM submissions WHERE key IN ({marks})", keys
                ).fetchone()
                if found:
                    connection.execute("ROLLBACK")
                    raise Duplicate(*found)
                connection.executemany(
                    "INSERT INTO submissions VALUES (?, ?, ?, 'reserved', ?)",
                    [(key, execution_id, session, utc_now()) for key in keys],
                )
                connection.execute("COMMIT")
        except (sqlite3.Error, OSError):
            raise Blocked("ledger_unavailable") from None

    def finish(self, execution_id: str, state: str) -> None:
        """Record the result of a reserved submission."""
        self._change(
            "UPDATE submissions SET state = ?, updated_at = ? WHERE execution_id = ?",
            (state, utc_now(), execution_id),
        )

    def release(self, execution_id: str) -> None:
        """Forget this run's reservation. Only when nothing was sent."""
        self._change("DELETE FROM submissions WHERE execution_id = ?", (execution_id,))

    def _change(self, statement: str, values: tuple) -> None:
        try:
            with closing(self._connect()) as connection:
                connection.execute(statement, values)
        except (sqlite3.Error, OSError):
            raise Blocked("ledger_unavailable") from None
