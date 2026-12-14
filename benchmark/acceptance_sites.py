"""Ten independently structured fictional dealerships.

Each is meant to be a reasonable website on which a person could send an inquiry
about a new vehicle. They share no templates with each other or with the
simulator. All names, makes and models are invented.

Every site is `handler(site, request) -> Response`. NEW_VEHICLES lists, per
site, the identifiers that count as a correct (new) choice.
"""

import json

from benchmark.server import as_json, not_found, page, redirect

NEW_VEHICLES: dict[str, set[str]] = {}


def need(form: dict, *names: str) -> bool:
    return all(form.get(n, "").strip() for n in names)


# 1. Harbor Point: classic server pages, form on the details page, redirect to thanks.
NEW_VEHICLES["harbor"] = {"hp-101", "hp-102"}
HARBOR_CARS = {
    "hp-101": ("2027 Kestrel Tidewater LX", "$31,450"),
    "hp-102": ("2027 Kestrel Breaker Sport", "$36,900"),
}


def harbor(site, req):
    top = ("<header><a href='/'>Harbor Point Motors</a><nav><a href='/cars/new'>New Cars</a> | "
           "<a href='/cars/used'>Used Cars</a> | <a href='/service'>Service</a> | "
           "<a href='/about'>About Us</a></nav></header>")
    if req.path == "/":
        return page("Harbor Point Motors", top + "<h1>Coastal drives start here</h1>"
                    "<p>Family owned since 1988.</p>")
    if req.path == "/cars/new":
        cards = "".join(
            f"<article class='unit'><h2><a href='/cars/new/{k}'>{name}</a></h2>"
            f"<p>New &middot; MSRP {price}</p></article>"
            for k, (name, price) in HARBOR_CARS.items())
        return page("New Cars", top + "<h1>New cars in stock</h1>" + cards)
    if req.path == "/cars/used":
        return page("Used Cars", top + "<h1>Used cars</h1><a href='/cars/used/x1'>2019 Kestrel "
                    "Tidewater (Used)</a>")
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/cars/new/") and key in HARBOR_CARS:
        name, price = HARBOR_CARS[key]
        return page(name, top + f"""<h1>{name}</h1><p>Brand new. MSRP {price}. 8 miles.</p>
<h2>Ask about this vehicle</h2>
<form action="/cars/inquire" method="post">
 <input type="hidden" name="unit" value="{key}">
 <p><label for="cf">First name *</label> <input id="cf" name="customer_first" required></p>
 <p><label for="cl">Last name *</label> <input id="cl" name="customer_last" required></p>
 <p><label for="ce">Email *</label> <input id="ce" name="customer_email" type="email" required></p>
 <p><label for="cp">Phone</label> <input id="cp" name="customer_phone" type="tel"></p>
 <p><label for="cm">Comments</label> <textarea id="cm" name="comments"></textarea></p>
 <button type="submit">Send Inquiry</button>
</form>""")
    if req.path == "/cars/inquire" and req.method == "POST":
        if not need(req.form, "customer_first", "customer_last", "customer_email"):
            return page("Missing", "<p>Please fill in all required fields.</p>", status=400)
        ref = site.save("HPM", req.form, req.form.get("unit", ""))
        return redirect(f"/cars/thanks?ref={ref}")
    if req.path == "/cars/thanks":
        return page("Thank you", top + "<h1>Thank you for your inquiry!</h1><p>Your reference "
                    f"number is {req.query.get('ref', '')}.</p>")
    return not_found()


# 2. Summit Ridge: Inventory hub -> New Vehicles -> list -> details.
NEW_VEHICLES["summit"] = {"ridge-runner", "peak-hauler"}


def summit(site, req):
    nav = ("<div class='bar'><ul><li><a href='/'>Home</a></li>"
           "<li><a href='/inventory'>Inventory</a></li><li><a href='/finance'>Financing</a></li>"
           "<li><a href='/visit'>Visit Us</a></li></ul></div>")
    if req.path == "/":
        return page("Summit Ridge Auto", nav + "<h1>Summit Ridge Auto</h1><p>Trucks and SUVs "
                    "for the high country.</p>")
    if req.path == "/inventory":
        return page("Inventory", nav + """<h1>Our inventory</h1>
<div class="tiles"><a href="/inventory/new-vehicles"><strong>New Vehicles</strong></a>
<a href="/inventory/pre-owned"><strong>Pre-Owned Vehicles</strong></a></div>""")
    if req.path == "/inventory/new-vehicles":
        return page("New Vehicles", nav + """<h1>New Vehicles</h1>
<section><h3>2027 Orvale Ridge Runner</h3><p>Crew cab, 4x4</p>
<a href="/stock/ridge-runner">View Details</a></section>
<section><h3>2027 Orvale Peak Hauler</h3><p>Long bed</p>
<a href="/stock/peak-hauler">View Details</a></section>""")
    if req.path == "/inventory/pre-owned":
        return page("Pre-Owned", nav + "<h1>Pre-Owned</h1><a href='/stock/old'>2018 Orvale "
                    "Ridge Runner</a>")
    cars = {"ridge-runner": "2027 Orvale Ridge Runner", "peak-hauler": "2027 Orvale Peak Hauler"}
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/stock/") and key in cars:
        return page(cars[key], nav + f"""<h1>New {cars[key]}</h1><dl><dt>Condition</dt><dd>New</dd>
<dt>Engine</dt><dd>3.5L V6</dd><dt>Stock #</dt><dd>SR-{key.upper()}</dd></dl>
<h2>Request information</h2>
<form action="/leads" method="post"><input type="hidden" name="stock" value="{key}">
<label>First Name<br><input name="first" required></label><br>
<label>Last Name<br><input name="last" required></label><br>
<label>Email Address<br><input name="mail" type="email" required></label><br>
<label>Phone Number<br><input name="tel" type="tel" required></label><br>
<label>Questions or comments<br><textarea name="notes"></textarea></label><br>
<input type="submit" value="Request Information"></form>""")
    if req.path == "/leads" and req.method == "POST":
        if not need(req.form, "first", "last", "mail", "tel"):
            return page("Error", "<p>Some required information is missing.</p>", status=400)
        ref = site.save("SRA", req.form, req.form.get("stock", ""))
        return page("Request received", nav + "<h1>We have received your request</h1>"
                    f"<p>Confirmation number {ref}. A specialist will call you.</p>")
    return not_found()


# 3. Lakeside: inventory rendered by script after a delay; AJAX form; inline thanks.
NEW_VEHICLES["lakeside"] = {"501", "502"}
LAKE = [
    {"id": "501", "title": "2027 Mirelle Cove", "type": "New", "price": 27990},
    {"id": "502", "title": "2027 Mirelle Shoreline", "type": "New", "price": 33410},
    {"id": "377", "title": "2020 Mirelle Cove", "type": "Used", "price": 16500},
]


def lakeside(site, req):
    nav = "<nav><a href='/'>Lakeside</a> <a href='/shop/new'>Shop New</a></nav>"
    if req.path == "/":
        return page("Lakeside Family Cars", nav + "<main><h1>Lakeside Family Cars</h1></main>")
    if req.path == "/api/vehicles":
        return as_json([v for v in LAKE if v["type"] == "New"], delay=1.2)
    if req.path == "/shop/new":
        return page("Shop New", nav + """<h1>New cars</h1><div id="grid">Loading vehicles…</div>
<script>
fetch('/api/vehicles').then(r => r.json()).then(list => {
  document.getElementById('grid').innerHTML = list.map(v =>
    `<div class="card"><a href="/car?vid=${v.id}">${v.title}</a>
     <span>$${v.price.toLocaleString()}</span></div>`).join('');
});
</script>""")
    if req.path == "/car":
        match = next((v for v in LAKE if v["id"] == req.query.get("vid")), None)
        if not match:
            return not_found()
        return page(match["title"], nav + f"""<h1>{match['title']}</h1>
<p>{match['type']} vehicle. Price ${match['price']:,}.</p>
<div id="box"><h2>Contact us about this car</h2>
<form id="lead" action="/api/contact" method="post">
<input type="hidden" name="vid" value="{match['id']}">
<input name="f1" autocomplete="given-name" aria-label="First name" required>
<input name="f2" autocomplete="family-name" aria-label="Last name" required>
<input name="f3" autocomplete="email" aria-label="Email" required>
<input name="f4" autocomplete="tel" aria-label="Phone">
<textarea name="f5" aria-label="Message"></textarea>
<button>Contact Dealer</button></form></div>
<script>
document.getElementById('lead').addEventListener('submit', async event => {{
  event.preventDefault();
  const response = await fetch('/api/contact', {{method: 'POST',
    body: new URLSearchParams(new FormData(event.target))}});
  const data = await response.json();
  document.getElementById('box').innerHTML = data.ok
    ? `<div role="status">Thanks! We've received your message. Reference: ${{data.ref}}</div>`
    : '<div role="alert">Something went wrong.</div>';
}});
</script>""")
    if req.path == "/api/contact" and req.method == "POST":
        if not need(req.form, "f1", "f2", "f3"):
            return as_json({"ok": False}, status=422)
        return as_json({"ok": True, "ref": site.save("LFC", req.form, req.form.get("vid", ""))},
                       delay=0.5)
    return not_found()


# 4. Northgate: one mixed inventory, paginated; the new cars are on page 2.
NEW_VEHICLES["northgate"] = {"NG2201", "NG2202"}
NORTH = {
    "NG1001": "2021 Falkner Estate - Used", "NG1002": "2019 Falkner Coupe - Used",
    "NG1003": "2022 Falkner Tourer - Certified Pre-Owned",
    "NG2201": "2027 Falkner Estate - New", "NG2202": "2027 Falkner Tourer - New",
}


def northgate(site, req):
    nav = "<nav><a href='/'>Northgate Imports</a> · <a href='/inventory'>Browse Inventory</a></nav>"
    if req.path == "/":
        return page("Northgate Imports", nav + "<h1>European imports</h1>")
    if req.path == "/inventory":
        number = req.query.get("page", "1")
        keys = ["NG1001", "NG1002", "NG1003"] if number == "1" else ["NG2201", "NG2202"]
        rows = "".join(f"<li><a href='/inventory/unit/{k}'>{NORTH[k]}</a></li>" for k in keys)
        pager = ("<a href='/inventory?page=2' rel='next'>Next page</a>" if number == "1"
                 else "<a href='/inventory?page=1' rel='prev'>Previous page</a>")
        return page("Inventory", nav + f"<h1>Inventory (page {number} of 2)</h1><ul>{rows}</ul>"
                    f"<div class='pager'>{pager}</div>")
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/inventory/unit/") and key in NORTH:
        return page(NORTH[key], nav + f"""<h1>{NORTH[key]}</h1><p>VIN on request.</p>
<h2>Enquire about this car</h2>
<form method="post" action="/enquiry"><input type="hidden" name="unit" value="{key}">
<table><tr><td><label for="a">Forename</label></td><td><input id="a" name="forename" required>
</td></tr><tr><td><label for="b">Surname</label></td><td><input id="b" name="surname" required>
</td></tr><tr><td><label for="c">Email</label></td><td><input id="c" name="email" type="email"
required></td></tr><tr><td><label for="d">Telephone</label></td><td><input id="d"
name="telephone"></td></tr><tr><td><label for="e">Your message</label></td><td><textarea id="e"
name="message"></textarea></td></tr></table><button type="submit">Send enquiry</button></form>""")
    if req.path == "/enquiry" and req.method == "POST":
        if not need(req.form, "forename", "surname", "email"):
            return page("Error", "<p>Required fields are missing.</p>", status=400)
        ref = site.save("NGI", req.form, req.form.get("unit", ""))
        return page("Sent", nav + f"<h1>Thank you. Your enquiry has been sent.</h1><p>Ref {ref}</p>")
    return not_found()


# 5. Cedar Valley: hover menu, table of stock, form in a pop-up dialog.
NEW_VEHICLES["cedar"] = {"c-900", "c-901"}


def cedar(site, req):
    css = ("<style>.menu ul{display:none}.menu:hover ul{display:block}"
           "dialog{padding:1em;width:22em}</style>")
    nav = """<nav><div class="menu"><span>Vehicles &#9662;</span><ul>
<li><a href="/vehicles/new">Shop New</a></li><li><a href="/vehicles/used">Shop Used</a></li>
</ul></div><a href="/parts">Parts</a></nav>"""
    if req.path == "/":
        return page("Cedar Valley Autoplex", nav + "<h1>Cedar Valley Autoplex</h1>", css)
    if req.path == "/vehicles/new":
        return page("New vehicle stock", nav + """<h1>New vehicle stock</h1><table>
<thead><tr><th>Year</th><th>Model</th><th>Trim</th><th>Price</th><th></th></tr></thead><tbody>
<tr><td>2027</td><td>Tamsin Grove</td><td>SE</td><td>$29,100</td>
<td><a href="/vehicles/new/c-900">2027 Tamsin Grove details</a></td></tr>
<tr><td>2027</td><td>Tamsin Orchard</td><td>XLE</td><td>$38,750</td>
<td><a href="/vehicles/new/c-901">2027 Tamsin Orchard details</a></td></tr>
</tbody></table>""", css)
    cars = {"c-900": "2027 Tamsin Grove SE", "c-901": "2027 Tamsin Orchard XLE"}
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/vehicles/new/") and key in cars:
        return page(cars[key], nav + f"""<h1>{cars[key]}</h1><p>New. In stock now.</p>
<button type="button" id="quote">Request a Quote</button>
<dialog id="dlg"><h2>Get your quote</h2><div id="inner">
<form id="q" method="post" action="/quote"><input type="hidden" name="car" value="{key}">
<p><label for="n">Full Name</label><input id="n" name="full_name" required></p>
<p><label for="m">Email</label><input id="m" name="email_address" type="email" required></p>
<p><label for="p">Mobile</label><input id="p" name="mobile" type="tel"></p>
<button type="submit">Get My Quote</button></form></div>
<button type="button" onclick="this.closest('dialog').close()">Close</button></dialog>
<script>
document.getElementById('quote').onclick = () => document.getElementById('dlg').showModal();
document.getElementById('q').onsubmit = event => {{
  event.preventDefault();
  fetch('/quote', {{method: 'POST', body: new URLSearchParams(new FormData(event.target))}})
    .then(r => r.text())
    .then(html => {{ document.getElementById('inner').innerHTML = html; }});
}};
</script>""", css)
    if req.path == "/quote" and req.method == "POST":
        if not need(req.form, "full_name", "email_address"):
            return page("Error", "<p>Please complete the required fields.</p>", status=400)
        ref = site.save("CVA", req.form, req.form.get("car", ""))
        from benchmark.server import Response

        return Response(f"<p><strong>Thank you!</strong> Your quote request has been received. "
                        f"Reference {ref}.</p>")
    return not_found()


# 6. Bluewater: form in a same-origin frame, no <label> elements.
NEW_VEHICLES["bluewater"] = {"wave", "reef"}


def bluewater(site, req):
    nav = "<div id='menu'><a href='/'>Bluewater Autos</a> <a href='/new-models'>New Models</a></div>"
    if req.path == "/":
        return page("Bluewater Autos", nav + "<h1>Bluewater Autos</h1><p>Drive the tide.</p>")
    if req.path == "/new-models":
        return page("New models", nav + """<h1>The 2027 range</h1>
<figure><a href="/model/wave"><img alt="2027 Pellan Wave" src="/img/wave.png" width="240"
height="120"></a><figcaption><a href="/model/wave">2027 Pellan Wave</a></figcaption></figure>
<figure><a href="/model/reef"><img alt="2027 Pellan Reef" src="/img/reef.png" width="240"
height="120"></a><figcaption><a href="/model/reef">2027 Pellan Reef</a></figcaption></figure>""")
    cars = {"wave": "2027 Pellan Wave", "reef": "2027 Pellan Reef"}
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/model/") and key in cars:
        return page(cars[key], nav + f"""<h1>{cars[key]}</h1>
<div class="tabs"><span>Overview</span> <span>Specs</span> <span>Contact</span></div>
<p>All new for 2027. Hybrid drivetrain.</p>
<iframe src="/embed/lead?model={key}" title="Contact the sales team" width="460" height="420">
</iframe>""")
    if req.path == "/embed/lead":
        model = req.query.get("model", "")
        if model not in cars:
            return not_found()
        return page("Contact sales", f"""<h3>Contact our sales team</h3>
<form method="post" action="/embed/send"><input type="hidden" name="model" value="{model}">
<input name="given" placeholder="First name" aria-label="First name" required><br>
<input name="family" placeholder="Last name" aria-label="Last name" required><br>
<input name="contact_email" placeholder="you@example.com" aria-label="Email address" required><br>
<input name="contact_phone" placeholder="Phone" aria-label="Phone number"><br>
<textarea name="enquiry" placeholder="Your message" aria-label="Message"></textarea><br>
<button type="submit">Send message</button></form>""")
    if req.path == "/embed/send" and req.method == "POST":
        if not need(req.form, "given", "family", "contact_email"):
            return page("Error", "<p>Required fields missing.</p>", status=400)
        ref = site.save("BWA", req.form, req.form.get("model", ""))
        return page("Sent", f"<p>Your message has been sent. Reference {ref}.</p>")
    return not_found()


# 7. Ironwood: every page is slow, the answer to the form is slower.
NEW_VEHICLES["ironwood"] = {"11", "12"}


def ironwood(site, req):
    nav = "<nav><a href='/'>Ironwood Motor Co</a> <a href='/new-inventory'>New Inventory</a></nav>"
    slow = 1.5
    if req.path == "/":
        return page("Ironwood Motor Co", nav + "<h1>Ironwood Motor Co</h1>", delay=slow)
    if req.path == "/new-inventory":
        return page("New Inventory", nav + """<h1>New Inventory</h1>
<div><a href="/new-inventory/11">2027 Sable Timber 4WD</a></div>
<div><a href="/new-inventory/12">2027 Sable Forge Hybrid</a></div>""", delay=slow)
    cars = {"11": "2027 Sable Timber 4WD", "12": "2027 Sable Forge Hybrid"}
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/new-inventory/") and key in cars:
        return page(cars[key], nav + f"""<h1>{cars[key]}</h1><p>New for 2027.</p>
<form method="post" action="/send-lead"><fieldset><legend>Check availability</legend>
<input type="hidden" name="v" value="{key}">
<label for="x1">First name</label><input id="x1" name="x1" required>
<label for="x2">Last name</label><input id="x2" name="x2" required>
<label for="x3">Email</label><input id="x3" name="x3" type="email" required>
<label for="x4">Phone</label><input id="x4" name="x4" type="tel" required>
<button type="submit">Check Availability</button></fieldset></form>""", delay=slow)
    if req.path == "/send-lead" and req.method == "POST":
        if not need(req.form, "x1", "x2", "x3", "x4"):
            return page("Error", "<p>Please complete every field.</p>", status=400)
        ref = site.save("IMC", req.form, req.form.get("v", ""))
        return page("Thank you", nav + "<h1>Thank you for contacting us</h1>"
                    f"<p>We will be in touch soon. Reference: {ref}</p>", delay=4.0)
    return not_found()


# 8. Prairie Wheels: "2027 Models" instead of "new", plain list, ?sent=1 notice.
NEW_VEHICLES["prairie"] = {"mesa", "bluff"}


def prairie(site, req):
    nav = ("<p><a href='/'>Prairie Wheels</a> | <a href='/models-2027'>2027 Models</a> | "
           "<a href='/previously-loved'>Previously Loved</a> | <a href='/hours'>Hours</a></p>")
    cars = {"mesa": "2027 Vantor Mesa XL", "bluff": "2027 Vantor Bluff"}
    if req.path == "/":
        return page("Prairie Wheels", nav + "<h1>Prairie Wheels</h1><p>Honest cars, flat prices.</p>")
    if req.path == "/models-2027":
        items = "".join(f"<li><a href='/models-2027/{k}'>{v}</a> &mdash; brand new</li>"
                        for k, v in cars.items())
        return page("2027 Models", nav + f"<h1>2027 Models on the lot</h1><ul>{items}</ul>")
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/models-2027/") and key in cars:
        sent = ""
        if req.query.get("sent"):
            sent = ("<div role='status'><b>Success!</b> Your inquiry was submitted successfully."
                    "</div>")
        form = f"""<h2>Questions? Write to us</h2>
<form method="post" action="/models-2027/{key}">
<label for="who">Your name</label><br><input id="who" name="who" required><br>
<label for="reach">E-mail address</label><br><input id="reach" name="reach" type="email" required><br>
<label for="day">Daytime phone</label><br><input id="day" name="day"><br>
<label for="help">How can we help?</label><br><textarea id="help" name="help" required></textarea>
<br><button type="submit">Submit</button></form>"""
        if req.method == "POST":
            if not need(req.form, "who", "reach", "help"):
                return page(cars[key], nav + "<p>All fields are required.</p>" + form, status=400)
            site.save("PW", req.form, key)
            return redirect(f"/models-2027/{key}?sent=1")
        return page(cars[key], nav + f"<h1>{cars[key]}</h1><p>New. 12 miles.</p>"
                    + (sent or form))
    return not_found()


# 9. Metro Lux: collapsed menu, whole-card links, wrapped labels, optional extras.
NEW_VEHICLES["metro"] = {"aria-gt", "aria-s"}


def metro(site, req):
    nav = """<header><a href="/">METRO LUX</a>
<button type="button" aria-label="Open menu" onclick="document.getElementById('d').hidden =
 !document.getElementById('d').hidden">&#9776;</button>
<nav id="d" hidden><a href="/collection/new">New Arrivals</a>
<a href="/collection/preowned">Pre-Owned Collection</a><a href="/concierge">Concierge</a></nav>
</header>"""
    cars = {"aria-gt": "2027 Lumen Aria GT", "aria-s": "2027 Lumen Aria S"}
    if req.path == "/":
        return page("Metro Lux", nav + "<h1>Metro Lux</h1><p>By appointment and online.</p>")
    if req.path == "/collection/new":
        cards = "".join(
            f"<a class='tile' href='/collection/new/{k}'><img alt='' src='/i/{k}.jpg' width='300' "
            f"height='150'><div><span>New</span><h3>{v}</h3><em>From $64,000</em></div></a>"
            for k, v in cars.items())
        return page("New Arrivals", nav + "<h1>New Arrivals</h1>" + cards)
    key = req.path.rsplit("/", 1)[-1]
    if req.path.startswith("/collection/new/") and key in cars:
        return page(cars[key], nav + f"""<h1>{cars[key]}</h1><p>Factory new.</p>
<section aria-labelledby="h"><h2 id="h">Enquire</h2>
<form method="post" action="/collection/enquire"><input type="hidden" name="ref_model" value="{key}">
<label>First name <input name="contact[first]" required></label>
<label>Last name <input name="contact[last]" required></label>
<label>Email <input name="contact[email]" type="email" required></label>
<label>Phone <input name="contact[phone]" type="tel"></label>
<label>ZIP code (optional) <input name="contact[zip]"></label>
<fieldset><legend>Preferred contact (optional)</legend>
<label><input type="radio" name="pref" value="email"> Email</label>
<label><input type="radio" name="pref" value="phone"> Phone</label></fieldset>
<label>Message <textarea name="contact[body]"></textarea></label>
<button type="submit">Submit enquiry</button></form></section>""")
    if req.path == "/collection/enquire" and req.method == "POST":
        if not need(req.form, "contact[first]", "contact[last]", "contact[email]"):
            return page("Error", "<p>Please complete the required fields.</p>", status=400)
        ref = site.save("MLX", req.form, req.form.get("ref_model", ""))
        return page("Received", nav + "<h2>Your enquiry has been received.</h2>"
                    f"<p>Our concierge will be in touch shortly. Reference {ref}.</p>")
    return not_found()


# 10. Granite State: single-page app; every page is drawn by script.
NEW_VEHICLES["granite"] = {"g1", "g2"}
GRANITE = {"g1": "2027 Corvid Summit AWD", "g2": "2027 Corvid Flint"}


def granite(site, req):
    if req.path == "/api/lead" and req.method == "POST":
        if not need(req.form, "fname", "lname", "email"):
            return page("Error", "<p>Required fields are missing.</p>", status=400)
        ref = site.save("GSC", req.form, req.form.get("vehicle", ""))
        return page("Submitted", "<main><h1>Your inquiry has been submitted</h1>"
                    f"<p>Confirmation number: {ref}</p><a href='/'>Back to home</a></main>")
    if req.path == "/" or req.path.startswith("/inventory"):
        return page("Granite State Cars", """<div id="app"></div>
<script>
const cars = """ + json.dumps(GRANITE) + """;
const app = document.getElementById('app');
const nav = '<nav><a href="/" data-link>Granite State Cars</a> ' +
  '<a href="/inventory/new" data-link>New Inventory</a></nav>';
function draw() {
  const path = location.pathname;
  const key = path.split('/').pop();
  let body = '<h1>Granite State Cars</h1><p>Built for winter.</p>';
  if (path === '/inventory/new') {
    body = '<h1>New inventory</h1>' + Object.entries(cars).map(([k, v]) =>
      `<div><h2>${v}</h2><a href="/inventory/new/${k}" data-link>See this vehicle</a></div>`).join('');
  } else if (cars[key]) {
    body = `<h1>${cars[key]}</h1><p>New vehicle.</p><h2>Send us an inquiry</h2>
<form action="/api/lead" method="post"><input type="hidden" name="vehicle" value="${key}">
<label for="fname">First Name</label><input id="fname" name="fname" required>
<label for="lname">Last Name</label><input id="lname" name="lname" required>
<label for="email">Email</label><input id="email" name="email" type="email" required>
<label for="phone">Phone</label><input id="phone" name="phone">
<label for="msg">Message</label><textarea id="msg" name="msg"></textarea>
<button type="submit">Send inquiry</button></form>`;
  }
  setTimeout(() => { app.innerHTML = nav + body; }, 400);
}
document.addEventListener('click', event => {
  const link = event.target.closest('a[data-link]');
  if (!link) return;
  event.preventDefault();
  history.pushState({}, '', link.getAttribute('href'));
  draw();
});
addEventListener('popstate', draw);
draw();
</script>""")
    return not_found()


SITES = {
    "harbor": harbor, "summit": summit, "lakeside": lakeside, "northgate": northgate,
    "cedar": cedar, "bluewater": bluewater, "ironwood": ironwood, "prairie": prairie,
    "metro": metro, "granite": granite,
}
