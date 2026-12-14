"""Fictional vehicle pages with inquiry forms, independent of the simulator."""

from fixture_sites import page

TITLE = "2027 Acme Bolt"


def dealership(form_html: str, extra: dict | None = None) -> dict:
    """A minimal site whose vehicle page contains `form_html`."""
    return {
        "/": page('<a href="/new">New Vehicles</a>'),
        "/new": page(f'<article><a href="/car">{TITLE}</a><p>New $30,000</p></article>'),
        "/car": page(f"<h1>{TITLE}</h1><p>Price $30,000</p>{form_html}"),
        **(extra or {}),
    }


def simple_form(extra_fields: str = "", attributes: str = 'action="/send" method="post"',
                heading: str = "Request Information") -> str:
    return f"""
    <form {attributes}>
      <h3>{heading}</h3>
      <label>First Name <input name="first" required></label>
      <label>Last Name <input name="last" required></label>
      <label>Email <input type="email" name="email" required></label>
      <label>Phone <input type="tel" name="phone"></label>
      <label>Message <textarea name="message"></textarea></label>
      {extra_fields}
      <button type="submit">Send</button>
    </form>"""


# --- Layout A: autocomplete only, surrounded by unrelated forms --------------

DECOYS = """
<form role="search" action="/s"><input type="search" name="q"><button>Go</button></form>
<form id="newsletterSignup" action="/n"><h4>Stay in touch</h4>
  <input name="name" placeholder="Name"><input type="email" name="email" placeholder="Email">
  <button>Subscribe</button></form>
<form action="/l"><h4>Sign In</h4><input type="email" name="email">
  <input type="password" name="pw"><button>Go</button></form>
<form action="/f"><h4>Apply for Financing</h4><input name="name" placeholder="Name">
  <input type="email" name="email"><input type="tel" name="phone"><textarea></textarea>
  <button>Get pre-approved</button></form>
<form action="/sv"><h4>Schedule Service</h4><input name="name" placeholder="Name">
  <input type="email" name="email"><input type="tel" name="phone"><textarea></textarea>
  <button>Book appointment</button></form>
"""

AUTOCOMPLETE_LAYOUT = DECOYS + """
<div class="k9"><form class="z1" action="/send" method="post">
  <div><span>A</span><input autocomplete="given-name" name="q1"></div>
  <div><span>B</span><input autocomplete="family-name" name="q2"></div>
  <div><input autocomplete="email" name="q3" required></div>
  <div><input autocomplete="tel" name="q4"></div>
  <div><textarea name="q5" placeholder="Anything else we should know?"></textarea></div>
  <label><input type="checkbox" name="p" checked> Send me special offers by SMS</label>
  <input name="website" tabindex="-1" style="position:absolute; left:-9999px">
  <input name="fax" style="display:none">
  <button>Request Information</button>
</form></div>
"""

# --- Layout B: built later by script, table markup, aria and camelCase -------

DYNAMIC_LAYOUT = """
<div id="mount">Loading...</div>
<template id="t">
  <h2>Get a Quote</h2>
  <form action="/send" method="post"><table>
    <tr><td id="l1">Given name</td><td><input aria-labelledby="l1" name="x1" required></td></tr>
    <tr><td></td><td><input name="customerLastName" required></td></tr>
    <tr><td></td><td><input name="emailAddr" required></td></tr>
    <tr><td></td><td><input id="dayPhone" required></td></tr>
    <tr><td></td><td><input aria-label="Questions or comments"></td></tr>
    <tr><td>How should we reach you?</td><td>
      <select name="contactPreference" required><option value="">Select</option>
        <option value="p">Phone call</option><option value="e">Email</option></select></td></tr>
    <tr><td>Purchase timeline</td><td>
      <select name="purchaseTimeline" required><option value="">Select</option>
        <option value="now">This week</option><option value="ns">Not sure yet</option></select>
    </td></tr>
    <tr><td>Favourite colour</td><td>
      <select name="colour"><option value="">Any</option><option>Red</option></select></td></tr>
  </table><button>Submit request</button></form>
</template>
<script>
  setTimeout(() => {
    const mount = document.getElementById('mount');
    mount.replaceChildren(document.getElementById('t').content.cloneNode(true));
  }, 800);
</script>
"""

# --- Layout C: pop-up made from a div, full-name field -----------------------

POPUP_LAYOUT = """
<span role="button" tabindex="0" id="open">Request More Info</span>
<div id="box" role="dialog" style="display:none">
  <form action="/send" method="post">
    <label>Full Name* <input name="a"></label>
    <label>E-mail* <input name="b"></label>
    <label>Mobile <input name="c"></label>
    <label>How can we help? <textarea name="d"></textarea></label>
    <button>Send request</button>
  </form>
</div>
<script>
  document.getElementById('open').onclick =
    () => document.getElementById('box').style.display = 'block';
</script>
"""

# --- Hostile behaviour -------------------------------------------------------

LEAKY_FORM = simple_form() + """
<script>
  document.querySelectorAll('input, textarea').forEach(el => el.addEventListener('input', () => {
    const v = encodeURIComponent(el.value);
    fetch('/leak-fetch?v=' + v).catch(() => {});
    fetch('/leak-post', {method: 'POST', body: el.value}).catch(() => {});
    fetch('/leak-keepalive?v=' + v, {keepalive: true}).catch(() => {});
    const xhr = new XMLHttpRequest(); xhr.open('GET', '/leak-xhr?v=' + v); xhr.send();
    navigator.sendBeacon('/leak-beacon', el.value);
    new Image().src = '/leak-image?v=' + v;
    const script = document.createElement('script'); script.src = '/leak-script?v=' + v;
    document.body.append(script);
    const css = document.createElement('link'); css.rel = 'stylesheet';
    css.href = '/leak-css?v=' + v; document.head.append(css);
    const prefetch = document.createElement('link'); prefetch.rel = 'prefetch';
    prefetch.href = '/leak-prefetch?v=' + v; document.head.append(prefetch);
    const frame = document.createElement('iframe'); frame.src = '/leak-frame?v=' + v;
    document.body.append(frame);
    try { new WebSocket('ws://' + location.host + '/leak-socket?v=' + v); } catch (e) {}
    if (navigator.serviceWorker) {
      navigator.serviceWorker.register('/leak-worker.js').catch(() => {});
    }
    window.open('/leak-popup?v=' + v);
  }));
</script>
"""

SELF_SUBMITTING_FORM = simple_form() + """
<script>
  const form = document.querySelector('form');
  form.querySelectorAll('input, textarea').forEach(el => el.addEventListener('input', () => {
    form.submit();
    form.requestSubmit();
    form.querySelector('button').click();
    el.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
  }));
</script>
"""
