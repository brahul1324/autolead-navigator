"""External execution, against HTTPS fixtures on this computer.

Nothing here leaves the machine. The host names end in ".test", which never
resolves. Two things are replaced: the name look-up returns a documentation
"public" address, and the final connection is redirected to a local TLS server.
The address check, certificate validation, the gateway, the permissions and the
browser are all real. External access is switched on only inside each test.
"""

import json
import shutil
import socket
import ssl
import subprocess
from contextlib import contextmanager
from pathlib import Path

import fixture_forms as forms
import pytest
from fixture_sites import redirect, run_in_thread
from observer import Observer
from test_autolead_security import EXPECTED_BODY, THANKS

from autolead import cli, runner, scope, transport
from autolead.config import Config
from autolead.models import SYNTHETIC_CONTACT, Blocked, Outcome

SITE = "dealer.example.test"
PROVIDER = "leads.provider.test"
PUBLIC_ADDRESS = "93.184.216.34"  # never connected to: `connect` is replaced


# --- certificates and a TLS observer ------------------------------------------------


def openssl_program() -> str:
    found = shutil.which("openssl") or r"C:\Program Files\Git\usr\bin\openssl.exe"
    assert Path(found).exists(), "these tests need openssl (it comes with Git for Windows)"
    return found


def make_certificates(folder: Path, names: list[str]) -> tuple[Path, ssl.SSLContext]:
    """A throwaway authority and one server certificate for `names`."""

    def run(*args: str) -> None:
        subprocess.run([openssl_program(), *args], cwd=folder, check=True, capture_output=True)

    (folder / "ca.cnf").write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=Test CA\n"
        "[ext]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign\n"
        "subjectKeyIdentifier=hash\n")
    (folder / "leaf.cnf").write_text(
        "basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\n"
        f"subjectAltName={','.join('DNS:' + n for n in names)}\n")
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", "ca.cnf",
        "-keyout", "ca.key", "-out", "ca.crt")
    run("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=server",
        "-keyout", "server.key", "-out", "server.csr")
    run("x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
        "-CAcreateserial", "-days", "2", "-extfile", "leaf.cnf", "-out", "server.crt")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "server.crt", folder / "server.key")
    return folder / "ca.crt", context


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    return make_certificates(tmp_path_factory.mktemp("ca"), [SITE, PROVIDER])


class TlsObserver(Observer):
    context: ssl.SSLContext

    def _serve(self, connection):
        try:
            connection.settimeout(self.timeout)
            wrapped = self.context.wrap_socket(connection, server_side=True)
        except (OSError, ssl.SSLError):
            connection.close()  # the client refused our certificate
            return
        super()._serve(wrapped)


@contextmanager
def observe_tls(pages: dict, context: ssl.SSLContext):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(32)
    observer = TlsObserver(pages, port=listener.getsockname()[1], _listener=listener)
    observer.context = context
    import threading

    threading.Thread(target=observer._accept, args=(listener,), daemon=True).start()
    try:
        yield observer
    finally:
        observer.stop_listening()


@pytest.fixture
def network(monkeypatch, certificates):
    """Switch external access on, and lead the named hosts to local TLS servers."""
    authority, _ = certificates
    ports: dict[str, int] = {}
    connections: list[str] = []
    current: list[str] = []

    def resolve(host):
        if host not in ports:
            raise Blocked("destination_not_resolved")
        current[:] = [host]
        return [PUBLIC_ADDRESS]

    def connect(address, timeout_s):
        assert address == PUBLIC_ADDRESS
        connections.append(current[0])
        return socket.create_connection(("127.0.0.1", ports[current[0]]), timeout=timeout_s)

    monkeypatch.setattr(scope, "EXTERNAL_ACCESS_ENABLED", True)
    monkeypatch.setattr(transport, "resolve", resolve)
    monkeypatch.setattr(transport, "connect", connect)
    monkeypatch.setenv("NODE_EXTRA_CA_CERTS", str(authority))
    monkeypatch.delenv("NODE_TLS_REJECT_UNAUTHORIZED", raising=False)

    class Network:
        def __init__(self):
            self.ports, self.connections = ports, connections

    return Network()


# --- helpers ---------------------------------------------------------------------


def entry(host=SITE, browse=True, fill=True, submit=True, form_hosts=()):
    return {"host": host, "browse": browse, "fill": fill, "submit": submit,
            "form_hosts": list(form_hosts), "approved_by": "Test Owner",
            "approved_on": "2026-12-13"}


def scope_data(*sites, contact=True):
    data = {"version": 1, "sites": list(sites) or [entry()]}
    if contact:
        data["contact"] = {"email": SYNTHETIC_CONTACT.email, "phone": SYNTHETIC_CONTACT.phone}
    return data


def settings(scope_file=None, mode="submit", **overrides) -> Config:
    base = {
        "scope": scope.parse_scope(scope_file or scope_data()),
        "submit_external": mode == "submit", "form_test": mode == "form_test",
        "content_wait_s": 2.0, "confirm_wait_s": 2.0, "submit_timeout_s": 8.0,
    }
    return Config(**base | overrides)


def execute(network, certificates, config, form_html=None, pages=None, url=f"https://{SITE}/"):
    routes = forms.dealership(form_html or forms.simple_form(), {"/send": THANKS, **(pages or {})})
    with observe_tls(routes, certificates[1]) as site:
        network.ports[SITE] = site.port
        result = run_in_thread(runner.run, url, config)
    return result, site


FETCH_FORM = forms.simple_form() + """<script>
const form = document.querySelector('form');
form.addEventListener('submit', async event => {
  event.preventDefault();
  const answer = await fetch('/send', {method: 'POST', body: new URLSearchParams(
      new FormData(form))});
  if (answer.ok) document.body.insertAdjacentHTML('beforeend',
      '<p>Thank you, your inquiry has been received.</p>');
});</script>"""


# --- it works ----------------------------------------------------------------------


@pytest.mark.parametrize(("compat", "html"), [(False, None), (True, FETCH_FORM)],
                         ids=["strict", "compatibility"])
def test_one_inquiry_is_sent_over_verified_https(network, certificates, compat, html):
    result, site = execute(network, certificates, settings(compatibility=compat), html)
    assert result.outcome == Outcome.CONFIRMED, result
    assert len(site.posts) == 1 and site.posts[0].body == EXPECTED_BODY and site.partial == []
    assert site.posts[0].headers["host"] == SITE
    assert site.posts[0].headers["origin"] == f"https://{SITE}"
    assert (result.environment, result.mode) == ("external", "submit_external")
    assert result.real_dealership_submission is True
    assert result.receiver_receipt == "not_verified"
    assert set(network.connections) == {SITE}


@pytest.mark.parametrize("mode", ["discovery", "form_test"])
def test_non_submitting_modes_send_nothing(network, certificates, mode):
    result, site = execute(network, certificates, settings(mode=mode))
    wanted = Outcome.VEHICLE_FOUND if mode == "discovery" else Outcome.FORM_READY
    assert result.outcome == wanted, result
    assert site.posts == [] and result.real_dealership_submission is False


def test_the_default_config_only_browses(network, certificates):
    config = Config(scope=scope.parse_scope(scope_data()), content_wait_s=2.0)
    result, site = execute(network, certificates, config)
    assert result.outcome == Outcome.VEHICLE_FOUND and site.posts == []


def test_cookies_and_token_round_trip(network, certificates):
    token = "tok9Xk82Lq0PvT5n"
    html = forms.simple_form(f"<input type='hidden' name='csrf_token' value='{token}'>")
    routes = {"/car": (200, {"Set-Cookie": "sid=s1x9Qk2LmZp; Secure; HttpOnly; Path=/"},
                       forms.dealership(html)["/car"][2])}
    result, site = execute(
        network, certificates, settings(compatibility=True), html, pages=routes)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].headers["cookie"] == "sid=s1x9Qk2LmZp"


def test_second_run_is_refused_even_under_a_new_session_name(network, certificates):
    routes = forms.dealership(forms.simple_form(), {"/send": THANKS})
    with observe_tls(routes, certificates[1]) as site:
        network.ports[SITE] = site.port
        first = run_in_thread(runner.run, f"https://{SITE}/", settings())
        second = run_in_thread(
            runner.run, f"https://{SITE}/", settings(test_session="something-else"))
    assert first.outcome == Outcome.CONFIRMED, first
    assert (second.outcome, second.reason) == (Outcome.BLOCKED, "duplicate_submission_prevented")
    assert len(site.posts) == 1


def test_no_answer_is_unconfirmed_not_success(network, certificates):
    result, site = execute(network, certificates, settings(), pages={"/send": None})
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert len(site.posts) == 1 and not result.site_acknowledged


# --- permissions ---------------------------------------------------------------------


def refused_before_any_connection(network, certificates, config, reason, url=f"https://{SITE}/"):
    result, site = execute(network, certificates, config, url=url)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, reason), result
    assert site.received == [] and network.connections == []


@pytest.mark.parametrize(("flags", "mode", "reason"), [
    ({"browse": False, "fill": False, "submit": False}, "discovery", "browse_not_permitted"),
    ({"fill": False, "submit": False}, "form_test", "fill_not_permitted"),
    ({"fill": False, "submit": False}, "submit", "fill_not_permitted"),
    ({"submit": False}, "submit", "submit_not_permitted"),
])
def test_missing_permission(network, certificates, flags, mode, reason):
    config = settings(scope_data(entry(**flags)), mode=mode)
    refused_before_any_connection(network, certificates, config, reason)


def test_switch_off_beats_a_complete_scope(network, certificates, monkeypatch):
    monkeypatch.setattr(scope, "EXTERNAL_ACCESS_ENABLED", False)
    refused_before_any_connection(network, certificates, settings(), "external_access_disabled")


@pytest.mark.parametrize(("config", "reason"), [
    ({"scope_file": scope_data(contact=False)}, "contact_not_approved"),
    ({"scope_file": {"version": 1, "sites": [entry()],
                     "contact": {"email": "other@example.com", "phone": "2025550100"}}},
     "contact_not_approved"),
    ({"mode": "discovery", "submit_local": True}, "external_site_needs_submit_external"),
    ({"authorized_form_hosts": frozenset({"127.0.0.1:9"}), "compatibility": True},
     "external_form_hosts_come_from_scope"),
])
def test_contact_and_mode_rules(network, certificates, config, reason):
    refused_before_any_connection(network, certificates, settings(**config), reason)


def test_plain_http_is_refused(network, certificates):
    refused_before_any_connection(
        network, certificates, settings(), "https_required", url=f"http://{SITE}/")


def test_local_site_cannot_use_submit_external():
    with pytest.raises(Blocked, match="local_site_needs_submit_local"):
        runner.check_request("http://127.0.0.1:5055/", Config(
            submit_external=True, authorized_hosts=frozenset({"127.0.0.1:5055"})))


def test_fill_permission_is_checked_again_before_typing(network, certificates, monkeypatch):
    """Even if the early check were skipped, nothing is typed without permission."""
    config = settings(scope_data(entry(fill=False, submit=False)), mode="form_test")
    monkeypatch.setattr(runner, "check_request",
                        lambda url, c: runner.authorize_target(url, c))
    result, site = execute(network, certificates, config)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "fill_not_permitted"), result
    assert result.filled_fields == [] and site.posts == []


# --- form providers ------------------------------------------------------------------


def provider_case(network, certificates, provider_entry, compat=True):
    form = forms.simple_form()
    holder = f"<iframe title='Contact' src='https://{PROVIDER}/widget' width=500 height=500>"
    widget = forms.dealership(form)["/car"]
    sites = [entry(form_hosts=[PROVIDER])]
    if provider_entry is not None:
        sites.append(entry(PROVIDER, **provider_entry))
    with observe_tls({"/widget": widget, "/send": THANKS}, certificates[1]) as partner:
        network.ports[PROVIDER] = partner.port
        result, site = execute(
            network, certificates, settings(scope_data(*sites), compatibility=compat),
            holder + "</iframe>")
    return result, site, partner


def test_provider_with_its_own_permissions(network, certificates):
    result, site, partner = provider_case(network, certificates, {})
    assert result.outcome == Outcome.CONFIRMED, result
    assert len(partner.posts) == 1 and site.posts == []


@pytest.mark.parametrize(("provider", "reason"), [
    ({"fill": False, "submit": False}, "fill_not_permitted"),
    ({"submit": False}, "submit_not_permitted"),
])
def test_provider_without_permission_gets_no_inquiry(network, certificates, provider, reason):
    result, site, partner = provider_case(network, certificates, provider)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, reason), result
    assert partner.posts == [] and site.posts == []


@pytest.mark.parametrize("compat", [True, False], ids=["unlisted", "strict"])
def test_provider_that_may_not_be_loaded_is_never_contacted(network, certificates, compat):
    provider = None if compat else {}
    result, site, partner = provider_case(network, certificates, provider, compat)
    assert result.outcome != Outcome.CONFIRMED, result
    assert partner.received == [] and PROVIDER not in network.connections


# --- TLS, destinations and redirects ---------------------------------------------------


@pytest.mark.parametrize("problem", ["untrusted", "wrong_name"])
def test_bad_certificate_is_refused(network, certificates, tmp_path, monkeypatch, problem):
    authority, context = make_certificates(
        tmp_path, [SITE if problem == "untrusted" else "someone.else.test"])
    if problem == "wrong_name":
        monkeypatch.setenv("NODE_EXTRA_CA_CERTS", str(authority))
    result, site = execute(network, (None, context), settings())
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "certificate_invalid"), result
    assert site.received == []


def test_disabled_certificate_checking_is_refused(network, certificates, monkeypatch):
    monkeypatch.setenv("NODE_TLS_REJECT_UNAUTHORIZED", "0")
    refused_before_any_connection(
        network, certificates, settings(), "certificate_checking_disabled")


@pytest.mark.parametrize("addresses", [
    ["127.0.0.1"], ["10.0.0.8"], ["192.168.1.1"], ["172.16.0.1"], ["169.254.169.254"],
    ["100.64.0.1"], ["0.0.0.0"], ["::1"], ["fe80::1"], ["fc00::1"], ["::ffff:127.0.0.1"],
    ["64:ff9b::a00:1"], ["224.0.0.1"], [PUBLIC_ADDRESS, "10.0.0.8"],
])
def test_name_that_leads_to_a_private_address(network, certificates, monkeypatch, addresses):
    monkeypatch.setattr(transport, "resolve", lambda host: addresses)
    result, site = execute(network, certificates, settings())
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "destination_not_public")
    assert site.received == [] and network.connections == []


@pytest.mark.parametrize("address", [PUBLIC_ADDRESS, "2606:2800:220:1:248:1893:25c8:1946"])
def test_public_addresses_are_accepted(address):
    assert transport.is_public(address)


@pytest.mark.parametrize("location", [
    "http://dealer.example.test/new", "https://other.example.test/new",
    "https://127.0.0.1/new", "https://dealer.example.test:8443/new",
])
def test_redirect_away_is_not_followed(network, certificates, location):
    result, site = execute(network, certificates, settings(),
                           pages={"/new": redirect(location)})
    assert (result.outcome, result.reason) == (
        Outcome.BLOCKED, "redirect_to_unexpected_origin"), result
    assert site.posts == [] and set(network.connections) == {SITE}


@pytest.mark.parametrize(("request_line", "reason"), [
    ("CONNECT other.example.test:443 HTTP/1.1", "host_not_in_scope"),
    (f"CONNECT {SITE}:80 HTTP/1.1", "port_not_authorized"),
    (f"GET http://{SITE}/ HTTP/1.1", "plain_request_refused"),
])
def test_gateway_refuses_everything_else(network, request_line, reason):
    with transport.gateway(frozenset({SITE}), 5.0) as server:
        with socket.create_connection(server.server_address, timeout=5) as client:
            client.sendall(f"{request_line}\r\n\r\n".encode())
            assert client.recv(100) == b""  # closed: no reply that could pass for a site's
    assert server.refusals == [reason] and network.connections == []


def test_gateway_obeys_the_switch(monkeypatch):
    monkeypatch.setattr(scope, "EXTERNAL_ACCESS_ENABLED", False)
    with transport.gateway(frozenset({SITE}), 5.0) as server:
        with pytest.raises(Blocked, match="external_access_disabled"):
            server.open_upstream(f"CONNECT {SITE}:443 HTTP/1.1\r\n\r\n".encode())


def test_proxy_settings_in_the_environment_cannot_go_around_the_gateway(
    network, certificates, monkeypatch
):
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, f"*,{SITE},.test")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # nothing listens there
    result, site = execute(network, certificates, settings())
    assert result.outcome == Outcome.CONFIRMED, result
    assert len(site.posts) == 1 and set(network.connections) == {SITE}

# --- command line --------------------------------------------------------------------


def test_command_line_dry_run_and_report(network, certificates, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no project .env
    scope_file = tmp_path / "scope.json"
    scope_file.write_text(json.dumps(scope_data()), encoding="utf-8")
    with observe_tls(forms.dealership(forms.simple_form()), certificates[1]) as site:
        network.ports[SITE] = site.port
        code = run_in_thread(cli.main, [
            f"https://{SITE}/", "--scope", str(scope_file), "--report-dir", "reports"])
    assert code == 0 and site.posts == []
    printed = json.loads(capsys.readouterr().out)
    assert (printed["environment"], printed["mode"]) == ("external", "discovery")
    assert list((tmp_path / "reports" / "external" / "executions").glob("*.json"))
    assert not (tmp_path / "reports" / "executions").exists()
