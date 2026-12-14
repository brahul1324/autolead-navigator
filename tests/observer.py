"""An independent network observer for tests. Plain sockets, no web framework.

It records exactly what arrives on the wire, so a test can check what was really
received instead of what the tool believes it sent.

A request counts as RECEIVED only when all of it arrived: the headers and as many
body bytes as they announce. Anything less is kept apart, in `partial`.
"""

import socket
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field

DROP = None  # a page that is read in full and then never answered


@dataclass(frozen=True)
class Received:
    method: str
    path: str
    headers: dict[str, str]  # names in lower case
    body: bytes


@dataclass(frozen=True)
class Partial:
    ended: str  # "eof" (closed early), "timeout" (went quiet) or "error"
    raw: bytes  # everything that did arrive
    body_bytes: int  # how much of the body that was
    announced: int | None  # Content-Length, if the headers arrived


@dataclass
class Observer:
    pages: dict
    port: int = 0
    timeout: float = 10.0  # how long to wait for the rest of a request
    received: list[Received] = field(default_factory=list)  # complete requests only
    partial: list[Partial] = field(default_factory=list)
    _listener: socket.socket | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def posts(self) -> list[Received]:
        return [r for r in self.received if r.method == "POST"]

    def stop_listening(self) -> None:
        """From now on, connecting fails: nothing can be received."""
        if self._listener:
            self._listener.close()
            self._listener = None

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return  # closed
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _read(self, connection: socket.socket) -> Received | None:
        """One whole request, or None after noting what little arrived."""
        data = b""
        announced = None
        ended = "eof"
        try:
            while True:
                if b"\r\n\r\n" in data:
                    head, body = data.split(b"\r\n\r\n", 1)
                    first, *lines = head.decode("latin-1").split("\r\n")
                    method, path, _ = first.split(" ", 2)
                    headers = {}
                    for line in lines:
                        name, value = line.split(":", 1)
                        headers[name.lower()] = value.strip()
                    announced = int(headers.get("content-length", 0))
                    if len(body) >= announced:
                        return Received(method, path, headers, body[:announced])
                chunk = connection.recv(65536)
                if not chunk:
                    break
                data += chunk
        except TimeoutError:
            ended = "timeout"
        except (OSError, ValueError):
            ended = "error"
        if data:
            body_bytes = len(data.split(b"\r\n\r\n", 1)[1]) if announced is not None else 0
            self.partial.append(Partial(ended, data, body_bytes, announced))
        return None

    def _serve(self, connection: socket.socket) -> None:
        with connection:
            connection.settimeout(self.timeout)
            request = self._read(connection)
            if request is None:
                return  # incomplete: no answer, as a real server could not give one
            self.received.append(request)
            response = self.pages.get(request.path, (404, {}, "Not here"))
            if response is DROP:
                return
            status, extra, text = response
            payload = text.encode()
            header_lines = {"Content-Type": "text/html; charset=utf-8", **extra,
                            "Content-Length": str(len(payload)), "Connection": "close"}
            reply = f"HTTP/1.1 {status} X\r\n" + "".join(
                f"{k}: {v}\r\n" for k, v in header_lines.items()) + "\r\n"
            try:
                connection.sendall(reply.encode("latin-1") + payload)
            except OSError:
                pass


@contextmanager
def observe(pages: dict, host: str = "127.0.0.1", port: int = 0, timeout: float = 10.0):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    listener = socket.socket(family, socket.SOCK_STREAM)
    listener.bind((host, port))
    listener.listen(32)
    observer = Observer(pages, port=listener.getsockname()[1], timeout=timeout, _listener=listener)
    threading.Thread(target=observer._accept, args=(listener,), daemon=True).start()
    try:
        yield observer
    finally:
        observer.stop_listening()
