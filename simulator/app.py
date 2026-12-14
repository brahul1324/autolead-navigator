"""Flask application for the fictional dealership simulator.

Lead records are kept in memory only and disappear when the program stops.
"""

import re
import time
import uuid

from flask import Flask, abort, current_app, jsonify, redirect, render_template, request, url_for

from simulator.scenarios import NEW_VEHICLES, SCENARIOS, USED_VEHICLES, Scenario

HOST = "127.0.0.1"

# Domains reserved for examples and testing (RFC 2606). Real addresses are refused.
RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
RESERVED_SUFFIXES = (".example", ".test", ".invalid")


def is_reserved_email(value: str) -> bool:
    match = re.fullmatch(r"[^@\s]+@([^@\s]+\.[^@\s]+)", value)
    if not match:
        return False
    domain = match.group(1).lower()
    return domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES)


def validate(scenario: Scenario, form) -> list[str]:
    """Return a list of error messages. An empty list means the input is valid."""
    errors = []
    for field in scenario.fields:
        value = form.get(field.name, "").strip()
        if not value:
            errors.append(f"{field.label} is required.")
        elif field.kind == "email" and not is_reserved_email(value):
            errors.append(f"{field.label} must be a test address such as name@example.com.")
        elif field.kind == "phone" and len(re.sub(r"\D", "", value)) < 7:
            errors.append(f"{field.label} must contain at least 7 digits.")
        elif field.kind == "select" and value not in field.options:
            errors.append(f"{field.label} has an invalid choice.")
    return errors


def get_scenario(scenario_id: str) -> Scenario:
    scenario = SCENARIOS.get(scenario_id)
    if scenario is None:
        abort(404)
    if scenario.slow:
        time.sleep(current_app.config["SLOW_DELAY_SECONDS"])
    return scenario


def get_vehicle(scenario: Scenario, vehicle_id: str):
    if scenario.layout != "empty" and scenario.nav_style != "none":
        for vehicle in NEW_VEHICLES:
            if vehicle.id == vehicle_id:
                return vehicle
    abort(404)


def create_app(slow_delay_seconds: float = 2.0) -> Flask:
    app = Flask(__name__)
    app.config["SLOW_DELAY_SECONDS"] = slow_delay_seconds
    # Refuse requests addressed to any other host name.
    app.config["TRUSTED_HOSTS"] = [HOST, "localhost"]
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    leads: list[dict] = []
    app.extensions["leads"] = leads

    @app.get("/")
    def index():
        return render_template("index.html", scenarios=SCENARIOS.values())

    @app.get("/d/<scenario_id>/")
    def home(scenario_id):
        scenario = get_scenario(scenario_id)
        return render_template("home.html", s=scenario)

    @app.get("/d/<scenario_id>/used")
    def used(scenario_id):
        scenario = get_scenario(scenario_id)
        return render_template("used.html", s=scenario, used=USED_VEHICLES)

    @app.get("/d/<scenario_id>/service")
    def service(scenario_id):
        scenario = get_scenario(scenario_id)
        return render_template("message.html", s=scenario, heading="Service Department",
                               text="Our fictional service bay is open on weekdays.")

    @app.post("/d/<scenario_id>/newsletter")
    def newsletter(scenario_id):
        # A decoy form: it never creates a lead.
        scenario = get_scenario(scenario_id)
        return render_template("message.html", s=scenario, heading="Newsletter",
                               text="You joined the newsletter. This is not a vehicle inquiry.")

    @app.get("/d/<scenario_id>/api/vehicles")
    def vehicles_api(scenario_id):
        scenario = get_scenario(scenario_id)
        if scenario.layout != "js":
            abort(404)
        return jsonify([
            {
                "name": v.name,
                "price": v.price,
                "url": url_for("vehicle_page", scenario_id=scenario.id,
                               detail_slug=scenario.detail_slug, vehicle_id=v.id),
            }
            for v in NEW_VEHICLES
        ])

    @app.get("/d/<scenario_id>/<inventory_slug>")
    def inventory(scenario_id, inventory_slug):
        scenario = get_scenario(scenario_id)
        if scenario.nav_style == "none" or inventory_slug != scenario.inventory_slug:
            abort(404)
        vehicles = () if scenario.layout == "empty" else NEW_VEHICLES
        return render_template("inventory.html", s=scenario, vehicles=vehicles)

    @app.get("/d/<scenario_id>/<detail_slug>/<vehicle_id>")
    def vehicle_page(scenario_id, detail_slug, vehicle_id):
        scenario = get_scenario(scenario_id)
        if detail_slug != scenario.detail_slug:
            abort(404)
        vehicle = get_vehicle(scenario, vehicle_id)
        return render_template("vehicle.html", s=scenario, vehicle=vehicle, errors=[], values={})

    @app.get("/d/<scenario_id>/inquiry-frame/<vehicle_id>")
    def inquiry_frame(scenario_id, vehicle_id):
        scenario = get_scenario(scenario_id)
        if scenario.form_mode != "iframe":
            abort(404)
        vehicle = get_vehicle(scenario, vehicle_id)
        return render_template("form_page.html", s=scenario, vehicle=vehicle, errors=[],
                               values={})

    @app.post("/d/<scenario_id>/inquiry/<vehicle_id>")
    def submit_inquiry(scenario_id, vehicle_id):
        scenario = get_scenario(scenario_id)
        vehicle = get_vehicle(scenario, vehicle_id)

        def show_errors(errors, status):
            page = render_template("form_page.html", s=scenario, vehicle=vehicle,
                                   errors=errors, values=request.form)
            return page, status

        if scenario.submit == "captcha":
            return show_errors(["CAPTCHA verification required. Automated access blocked."], 403)
        if scenario.submit == "server_error":
            return render_template("message.html", s=scenario, heading="Something went wrong",
                                   text="Internal server error (simulated)."), 500

        errors = validate(scenario, request.form)
        if scenario.submit == "reject":
            errors.append("We could not accept your request. Please check your details.")
        if errors:
            return show_errors(errors, 422)

        reference = f"SIM-{uuid.uuid4().hex[:8].upper()}"
        leads.append({
            "reference": reference,
            "scenario": scenario.id,
            "vehicle": vehicle.id,
            "fields": {f.name: request.form[f.name].strip() for f in scenario.fields},
        })

        if scenario.submit == "unconfirmed":
            # Saved, but the visitor cannot tell. Retrying would create a duplicate.
            return render_template("message.html", s=scenario, heading="Please wait",
                                   text="Your request is being processed.")

        return redirect(url_for("confirmation", scenario_id=scenario.id, reference=reference),
                        code=303)

    @app.get("/d/<scenario_id>/confirmation/<reference>")
    def confirmation(scenario_id, reference):
        scenario = get_scenario(scenario_id)
        for lead in leads:
            if lead["reference"] == reference and lead["scenario"] == scenario.id:
                return render_template("confirmation.html", s=scenario, reference=reference)
        abort(404)

    # For tests only. The future automation tool must not read this.
    @app.get("/_sim/leads")
    def list_leads():
        return jsonify(leads)

    return app
