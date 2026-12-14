"""Shared test setup for the simulator."""

import threading

import pytest
from werkzeug.serving import make_server

from autolead import ledger
from simulator import HOST, create_app


@pytest.fixture(autouse=True)
def separate_ledger(tmp_path_factory, monkeypatch):
    """Every test gets its own empty ledger, never the project's real one."""
    path = tmp_path_factory.mktemp("ledger") / "ledger.db"
    monkeypatch.setattr(ledger, "DEFAULT_PATH", path)
    return path


@pytest.fixture
def app():
    app = create_app(slow_delay_seconds=0.3)
    app.config["TESTING"] = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def leads(app):
    return app.extensions["leads"]


@pytest.fixture
def live_url(app):
    """Run the simulator on a free loopback port for browser tests."""
    server = make_server(HOST, 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://{HOST}:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)
