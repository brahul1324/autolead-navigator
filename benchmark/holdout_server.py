"""Server for the holdout benchmark. Standard library only.

Like server.py, but handlers can also see request headers and set cookies, which
real dealership sites use for sessions and anti-forgery tokens.
"""

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote_plus, urlsplit


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, str]
    form: dict[str, str]
    body: str
    content_type: str
    headers: dict[str, str]
    cookies: dict[str, str]


@dataclass
class Response:
    body: str = ""
    status: int = 200
    content_type: str = "text/html; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0


def page(title: str, body: str, head: str = "", **kwargs) -> Response:
    return Response(
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width'><title>{title}</title>{head}"
        f"</head><body>{body}</body></html>",
        **kwargs,
    )


def redirect(location: str, status: int = 303, **kwargs) -> Response:
    return Response(status=status, headers={"Location": location}, **kwargs)


def as_json(data, **kwargs) -> Response:
    return Response(json.dumps(data), content_type="application/json", **kwargs)


def not_found() -> Response:
    return page("Not found", "<h1>Page not found</h1>", status=404)


class Site:
    """One running dealership (or partner service)."""

    def __init__(self, handler: Callable):
        self.handler = handler
        self.leads: list[dict] = []
        self.seen: list[str] = []
        self.submissions_received = 0
        self.neighbour = ""
        self.state: dict = {}
        self._lock = threading.Lock()
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                content_type = self.headers.get("Content-Type", "")
                parts = urlsplit(self.path)
                form = {}
                if content_type.startswith("application/x-www-form-urlencoded"):
                    form = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                headers = {k.lower(): v for k, v in self.headers.items()}
                cookies = {}
                for item in headers.get("cookie", "").split(";"):
                    name, _, value = item.strip().partition("=")
                    if name:
                        cookies[name] = value
                with site._lock:
                    site.seen.append(unquote_plus(f"{self.command} {self.path} {body}"))
                    if self.command == "POST":
                        site.submissions_received += 1
                response = site.handler(site, Request(
                    self.command, parts.path, query, form, body, content_type, headers, cookies))
                if response.delay:
                    time.sleep(response.delay)
                data = response.body.encode("utf-8")
                try:
                    self.send_response(response.status)
                    self.send_header("Content-Type", response.content_type)
                    self.send_header("Content-Length", str(len(data)))
                    for name, value in response.headers.items():
                        self.send_header(name, value)
                    for name, value in response.cookies.items():
                        self.send_header("Set-Cookie", f"{name}={value}; Path=/; HttpOnly")
                    self.end_headers()
                    self.wfile.write(data)
                except (ConnectionError, OSError):
                    pass

            do_GET = do_POST = _serve

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.address = f"127.0.0.1:{self.server.server_port}"
        self.url = f"http://{self.address}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def save(self, prefix: str, fields: dict, vehicle: str) -> str:
        with self._lock:
            reference = f"{prefix}-{4100 + len(self.leads) * 23}"
            self.leads.append({"reference": reference, "vehicle": vehicle, "fields": fields})
        return reference

    def close(self):
        self.server.shutdown()
        self.server.server_close()
