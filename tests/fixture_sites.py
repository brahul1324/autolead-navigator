"""Small fictional sites for testing discovery, independent of the simulator.

Uses only the standard library, so markup and addresses differ from the
simulator's templates.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def run_in_thread(function, *args):
    """Run code that starts its own Playwright, which cannot share a thread
    with the Playwright instance used by pytest-playwright."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(function, *args).result()


def page(body: str, title: str = "Fixture") -> tuple:
    html = f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"
    return 200, {}, html


def redirect(location: str) -> tuple:
    return 302, {"Location": location}, ""


def delayed(seconds: float, response: tuple):
    def respond():
        time.sleep(seconds)
        return response

    return respond


@dataclass
class Site:
    url: str
    requests: list[str] = field(default_factory=list)  # "METHOD /path"
    bodies: list[str] = field(default_factory=list)  # bodies of POST requests

    @property
    def posts(self) -> list[str]:
        return [r for r in self.requests if r.startswith("POST")]

    @property
    def host_port(self) -> str:
        return self.url.removeprefix("http://")


@contextmanager
def serve(pages: dict):
    """Serve {path: response} on a free loopback port."""
    site = Site(url="")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            site.requests.append(f"{self.command} {self.path}")
            if self.command == "POST":
                length = int(self.headers.get("Content-Length", 0))
                site.bodies.append(self.rfile.read(length).decode())
            response = pages.get(self.path, (404, {}, "Not here"))
            if callable(response):
                response = response()
            if response is None:  # hang up without answering
                self.close_connection = True
                return
            status, headers, body = response
            data = body.encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)
            except ConnectionError:
                pass  # the browser gave up, as in the timeout test

        do_POST = do_GET

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    site.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield site
    finally:
        server.shutdown()
        server.server_close()


# --- Unfamiliar layout 1: menu built by JavaScript, clickable image tiles ----

TILES = {
    "/": page("""
        <div class="bar"><button aria-expanded="false" id="burger">Menu</button>
        <div id="drawer"></div></div>
        <p>Welcome.</p><a href="/about">About Us</a>
        <script>
          document.getElementById('burger').onclick = () => {
            document.getElementById('drawer').innerHTML =
              '<a href="/offers">New! Service Specials</a>' +
              '<a href="/news">Latest News</a>' +
              '<a href="/lot/approved">Certified Pre-Owned Cars</a>' +
              '<a href="/lot/fresh">See our new stock</a>';
          };
        </script>"""),
    "/lot/fresh": page("""
        <h1>Fresh Arrivals</h1>
        <div class="wall">
          <div class="t"><a href="unit?id=1"><div>2022 Quillon Vega</div>
            <div>Certified Pre-Owned $19,000</div></a></div>
          <div class="t"><a href="unit?id=2"><div>2027 Quillon Vega Sport</div>
            <div>MSRP $29,000</div></a></div>
          <div class="t"><a href="unit?id=3"><div>2027 Quillon Vega Touring</div>
            <div>MSRP $32,000</div></a></div>
        </div>"""),
    "/lot/unit?id=2": page("""
        <h1>2027 Quillon Vega Sport</h1><p>MSRP $29,000. VIN FICTIONAL0000002.</p>"""),
}

# --- Unfamiliar layout 2: icon link, redirect, sections with two links each --

SECTIONS = {
    "/": page("""
        <div class="top">
          <a href="go/stock" aria-label="Browse new cars"><svg width="20" height="20"></svg></a>
          <a href="/second-hand">Pre-owned</a>
        </div>"""),
    "/go/stock": redirect("../catalogue/index"),
    "/catalogue/index": page("""
        <h1>Our new range</h1>
        <div>
          <section><h4>2018 Tavo Ridge</h4><p>45,000 miles, $9,000</p>
            <a href="ridge">Explore</a></section>
          <section><h4>2027 Tavo Meridian</h4><p>From $33,000</p>
            <a href="meridian">Explore</a> <a href="/quote?m=1">Get a quote</a></section>
          <section><h4>2027 Tavo Summit</h4><p>From $41,000</p>
            <a href="summit">Explore</a> <a href="/quote?m=2">Get a quote</a></section>
        </div>"""),
    "/catalogue/meridian": page("""
        <h2>2027 Tavo Meridian</h2><h3>Specifications</h3><p>Fictional.</p>"""),
}

# --- Misleading links --------------------------------------------------------

MISLEADING = {
    "/": page("""
        <a href="/news">New Car News</a>
        <a href="/arrivals">New Arrivals</a>
        <a href="/showroom">Showroom</a>"""),
    "/arrivals": page("""
        <h1>Used Arrivals</h1>
        <article><a href="/car/old">2027 Brindle Fox</a><p>$12,000</p></article>"""),
    "/news": page("""
        <h1>News</h1><article><a href="/story">Our 2027 plans</a></article>"""),
    "/showroom": page("""
        <h1>Showroom</h1>
        <article><a href="/car/wrong">2027 Brindle Otter</a><p>New, $22,000</p></article>
        <article><a href="/car/right">2027 Brindle Lynx</a><p>New, $27,000</p></article>"""),
    # The first link leads to a different vehicle, so it must be rejected.
    "/car/wrong": page("<h1>2019 Brindle Mole</h1><p>Price $5,000</p>"),
    "/car/right": page("<h1>2027 Brindle Lynx</h1><p>Price $27,000</p>"),
}
