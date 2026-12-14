"""The way out to approved external sites: a small gateway on this computer.

Playwright's request client (the only thing that can reach the network, see
browser.py) is pointed at this gateway. The gateway:
  - accepts only CONNECT to an approved host name on port 443, so nothing can be
    sent in plain text;
  - looks the name up ONCE, refuses it unless every address is a public one, and
    connects to an address it has checked, so a second look-up cannot redirect it
    to this computer or a private network;
  - then passes the encrypted bytes through without reading them.

TLS runs end to end between the request client and the site, which checks the
certificate against the host name. Redirects are never followed here.
"""

import ipaddress
import os
import re
import select
import socket
import socketserver
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from autolead import scope
from autolead.models import Blocked

PORT = 443
CONNECT_LINE = re.compile(rb"CONNECT ([A-Za-z0-9.\-]{1,253}):(\d{1,5}) HTTP/1\.[01]")
# Addresses that look public but lead to an IPv4 address chosen by the name's owner.
TRANSLATED = ipaddress.ip_network("64:ff9b::/96")
MAX_HEAD = 8192
IDLE_S = 120


def resolve(host: str) -> list[str]:
    try:
        answers = socket.getaddrinfo(host, PORT, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Blocked("destination_not_resolved") from None
    return list(dict.fromkeys(answer[4][0] for answer in answers))


def connect(address: str, timeout_s: float) -> socket.socket:
    return socket.create_connection((address, PORT), timeout=timeout_s)


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.version == 6 and ip in TRANSLATED:
        return False
    return ip.is_global and not ip.is_multicast


def destination_addresses(host: str) -> list[str]:
    """The checked addresses of `host`. One unacceptable address refuses them all."""
    addresses = resolve(host)
    if not addresses:
        raise Blocked("destination_not_resolved")
    if not all(is_public(address) for address in addresses):
        raise Blocked("destination_not_public")
    return addresses


def require_certificate_checking() -> None:
    """The request client can be told by the environment to skip certificate checks."""
    if os.environ.get("NODE_TLS_REJECT_UNAUTHORIZED", "").strip() == "0":
        raise Blocked("certificate_checking_disabled")


class Gateway(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, hosts: frozenset[str], timeout_s: float):
        self.hosts = hosts
        self.timeout_s = timeout_s
        self.refusals: list[str] = []  # short reason codes, for the report
        self.stopping = threading.Event()

        class Handler(socketserver.BaseRequestHandler):
            def handle(handler):
                self.serve(handler.request)

        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def open_upstream(self, head: bytes) -> socket.socket:
        """Check the request and connect. Raise Blocked if it may not go there."""
        if not scope.EXTERNAL_ACCESS_ENABLED:
            raise Blocked("external_access_disabled")
        match = CONNECT_LINE.fullmatch(head.split(b"\r\n", 1)[0])
        if not match:
            raise Blocked("plain_request_refused")
        host = match.group(1).decode("ascii").lower()
        if host not in self.hosts:
            raise Blocked("host_not_in_scope")
        if int(match.group(2)) != PORT:
            raise Blocked("port_not_authorized")
        for address in destination_addresses(host):
            try:
                return connect(address, self.timeout_s)
            except OSError:
                continue  # every address was checked, so trying the next is safe
        raise Blocked("destination_unreachable")

    def serve(self, client: socket.socket) -> None:
        client.settimeout(self.timeout_s)
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = client.recv(1024)
                if not chunk or len(head) > MAX_HEAD:
                    return
                head += chunk
            try:
                upstream = self.open_upstream(head)
            except Blocked as refused:
                # Close without a reply: any HTTP answer from here would be taken
                # for the website's own.
                self.refusals.append(refused.reason)
                return
            with upstream:
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self.relay(client, upstream)
        except OSError:
            return  # either side went away

    def relay(self, client: socket.socket, upstream: socket.socket) -> None:
        other = {client: upstream, upstream: client}
        idle = 0.0
        while not self.stopping.is_set() and idle < IDLE_S:
            ready, _, _ = select.select(list(other), [], [], 0.5)
            idle = 0.0 if ready else idle + 0.5
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                other[source].sendall(data)


@contextmanager
def gateway(hosts: frozenset[str], timeout_s: float) -> Iterator[Gateway]:
    server = Gateway(hosts, timeout_s)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.stopping.set()
        server.shutdown()
        server.server_close()
