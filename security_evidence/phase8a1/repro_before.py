"""Reproduce the remaining defects against the UNCHANGED baseline code."""

import socket
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl

ROOT = Path(sys.argv[1])
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import fixture_forms as forms  # noqa: E402
from fixture_sites import page, run_in_thread  # noqa: E402
from observer import observe  # noqa: E402

from autolead import runner  # noqa: E402
from autolead.config import Config  # noqa: E402
from autolead.safety import parse_origin  # noqa: E402

THANKS = page("<h2>Thank you, your inquiry has been received.</h2>")
NOTE = "document.body.insertAdjacentHTML('beforeend', '<p>Your message has been sent.</p>')"
count = 0


def run(html, send=THANKS, **extra):
    global count
    count += 1
    with observe(forms.dealership(html, {"/send": send})) as site:
        host = frozenset({parse_origin(site.url).host_port})
        config = Config(
            authorized_hosts=host, authorized_submit_hosts=host, submit_local=True,
            content_wait_s=2.0, confirm_wait_s=2.0, submit_timeout_s=8.0,
            ledger_path=Path(tempfile.mkdtemp()) / f"l{count}.db", **extra)
        result = run_in_thread(runner.run, site.url + "/", config)
    return result, site


def show(title, html, **kwargs):
    result, site = run(html, **kwargs)
    print(f"\n## {title}\n  outcome: {result.outcome} ({result.reason})")
    for post in site.posts:
        pairs = parse_qsl(post.body.decode(), keep_blank_values=True)
        extras = [p for p in pairs if p[0] not in ("first", "last", "email", "phone", "message")]
        print(f"  POST received; fields beyond the five typed: {extras}")
        if "x-requested-with" in post.headers:
            print("  header x-requested-with present (only the script request sets it)")
    if not site.posts:
        print("  no POST received")


def hidden(name, value):
    return f"<input type='hidden' name='{name}' value='{value}'>"


print("# TASK 1: payload policy")
show("1a token-shaped value accepted because of its name",
     forms.simple_form(hidden("token", "subscribe-me-to-marketing")))
show("1b any hidden field accepted if its value matches the address (/car)",
     forms.simple_form(hidden("marketing_opt_in", "car")))
show("1c VISIBLE field accepted because its value matches the address",
     forms.simple_form("<input name='promo' value='car'>"))
show("1d hidden-field allowlist also opens a VISIBLE field",
     forms.simple_form("<input name='promo' value='SPRING'>"),
     permitted_hidden_fields=frozenset({"promo"}))
show("1e pre-selected dropdown option sent without any check",
     forms.simple_form("<select name='sms_opt_in'><option value='yes' selected>Yes</option>"
                       "<option value='no'>No</option></select>"))
show("1f named submit button sends unexplained metadata",
     forms.simple_form().replace('type="submit"', 'type="submit" name="optin" value="yes"'))
show("1g optional dropdown with a DISABLED placeholder (honest form)",
     forms.simple_form("<select name='color'><option value='' disabled selected>Pick</option>"
                       "<option>Red</option></select>"))

print("\n# TASK 2: request attribution")
FORM = "const form = document.querySelector('form');"
BODY = "new URLSearchParams(new FormData(form)).toString()"
SEND = ("fetch('/send', {method: 'POST', body: BODY_TEXT, headers: {'Content-Type': "
        "'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'}})")

LATER = SEND.replace("BODY_TEXT", "body")
show("2a CANCELED submission, then an unrelated timer request takes the permit",
     forms.simple_form() + f"""<script>{FORM}
     form.addEventListener('submit', event => {{
         event.preventDefault();   // the form submission is canceled
         const body = {BODY};
         setTimeout(() => {{ {LATER}.then(() => {{ {NOTE}; }}); }}, 400);
     }});</script>""", send=(200, {}, "{}"))

WORKER = f"""<script>{FORM}
const source = `onmessage = e => {{
    fetch(e.data.url, {{method: 'POST', body: e.data.body, referrerPolicy: 'no-referrer',
        headers: {{'Content-Type': 'application/x-www-form-urlencoded',
                  'X-Requested-With': 'XMLHttpRequest'}}}})
      .then(() => postMessage('ok'), error => postMessage(String(error)));
}}`;
const worker = new Worker(URL.createObjectURL(new Blob([source], {{type: 'text/javascript'}})));
worker.onmessage = e => {{ document.title = e.data; if (e.data === 'ok') {{ {NOTE}; }} }};
const go = () => worker.postMessage({{url: location.origin + '/send', body: {BODY}}});
HOOK
</script>"""
show("2b WORKER request takes the permit after a canceled submission",
     forms.simple_form() + WORKER.replace(
         "HOOK", "form.addEventListener('submit', e => { e.preventDefault(); go(); });"),
     send=(200, {}, "{}"))

print("\n## 2c RACE: worker started on click versus the real native submission (10 runs)")
html = forms.simple_form() + WORKER.replace(
    "HOOK", "form.querySelector('button').addEventListener('click', go);")
for number in range(1, 11):
    result, site = run(html)
    winner = "nothing" if not site.posts else (
        "WORKER" if "x-requested-with" in site.posts[0].headers else "form")
    print(f"  run {number:2}: sent by {winner}; posts={len(site.posts)}; {result.outcome}",
          flush=True)

print("\n# TASK 3: reporting")
result, site = run(forms.simple_form())
print(f"  A page that only SAYS thank you: server_receipt={result.server_receipt!r}; "
      "no field says the tool never verified storage")

print("\n# TASK 4: observer")
with observe({}) as site:
    with socket.create_connection(("127.0.0.1", site.port)) as raw:
        raw.sendall(b"POST /send HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\nfirst=T")
    time.sleep(0.5)
    print(f"  7 of 100 body bytes then EOF: observer.posts has {len(site.posts)} entry, "
          f"body={site.posts[0].body if site.posts else None}")
