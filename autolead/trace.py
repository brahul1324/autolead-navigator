"""Record what happened during one run: stages, timings and events.

This only collects. Cleaning and saving happen in report.py.
"""

import re
import secrets
import time
from contextlib import contextmanager
from datetime import UTC, datetime

from autolead.models import StopRun

EXECUTION_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_execution_id() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


class Trace:
    def __init__(self, want_screenshot: bool = False):
        self.execution_id = new_execution_id()
        self.started_at = utc_now()
        self.finished_at: str | None = None
        self.stages: list[dict] = []
        self.events: list[dict] = []
        self.current: str | None = None
        self.duplicate_protection: dict = {"status": "not_applicable"}
        self.want_screenshot = want_screenshot
        self.screenshot: bytes | None = None

    def event(self, name: str, level: str = "info", **details) -> None:
        self.events.append({
            "time": utc_now(), "level": level, "stage": self.current,
            "event": name, "details": details,
        })

    @contextmanager
    def stage(self, name: str):
        """Time one step and note how it ended."""
        previous, self.current = self.current, name
        started = time.monotonic()
        self.event("stage_started")
        status, reason = "completed", None
        try:
            yield
        except StopRun as stop:
            status, reason = "stopped", stop.reason
            raise
        except BaseException as error:
            status, reason = "failed", type(error).__name__
            raise
        finally:
            duration = round(time.monotonic() - started, 3)
            self.stages.append(
                {"name": name, "status": status, "reason": reason, "duration_s": duration})
            self.event("stage_finished", "info" if status == "completed" else "warning",
                       status=status, reason=reason, duration_s=duration)
            self.current = previous
