"""Prove each holdout site works for a person, without using the tool at all.

    python -m benchmark.holdout_walkthrough

The clicks are written out by hand for each site. If one fails, that website is
broken and its benchmark result would mean nothing.
"""

import sys

from playwright.sync_api import sync_playwright

from benchmark.holdout_server import Site
from benchmark.holdout_sites import NEW_VEHICLES, PARTNERS, SITES

# (clicks, fields as (selector, value), button name, words afterwards, frame)
EMAIL = "walk@example.com"
SCRIPTS = {
    "cascade": (["text=New Vehicles", "text=2027 Halden Ranger 4x4"],
                [("first_name", "Walk"), ("last_name", "Test"), ("email", EMAIL)], "Send",
                "Thank you for contacting us", None),
    "redwood": (["text=Shop New", "text=2027 Calder Pathfinder"],
                [("fn", "Walk"), ("ln", "Test"), ("em", EMAIL)], "Send message",
                "Your message has been sent", None),
    "brookfield": (["text=New Inventory", "text=2027 Ostrand Meadow GT"],
                   [("name", "Walk Test"), ("email", EMAIL)], "Ask", "has been received", None),
    "eastgate": (["text=New Inventory", "text=2027 Verano Tundra Crew"],
                 [("first", "Walk"), ("last", "Test"), ("mail", EMAIL)], "Send request",
                 "request has been sent", "iframe"),
    "lonepine": (["text=New Cars", "text=2027 Tarn Summit XL", "#open"],
                 [("fname", "Walk"), ("lname", "Test"), ("mail", EMAIL)], "Check availability",
                 "Thank you for your inquiry", None),
    "delta": (["text=Vehicles", "text=Browse new vehicles", "text=2027 Kessel Runner >> nth=0"],
              [("first", "Walk"), ("last", "Test"), ("email", EMAIL)], "Send",
              "We have received your inquiry", None),
    "quarry": (["text=Brand New", "text=2027 Brannock Ledge"],
               [("who", "Walk Test"), ("email", EMAIL)], "Contact us",
               "received your message", None),
    "summitview": (["text=Inventory", "text=Details >> nth=0"],
                   [("a", "Walk"), ("b", "Test"), ("c", EMAIL)], "Send inquiry",
                   "inquiry has been submitted", None),
    "willow": (["text=New", "text=2027 Ashby Courier >> nth=0"],
               [("first", "Walk"), ("last", "Test"), ("email", EMAIL)], "Send",
               "inquiry has been submitted", None),
    "ember": (["text=New Arrivals", "text=2027 Solan Blaze"],
              [("n1", "Walk"), ("n2", "Test"), ("n3", EMAIL)], "Send",
              "inquiry was received", "iframe"),
}


def walk(page, name: str) -> str:
    clicks, fields, button, words, frame = SCRIPTS[name]
    site = Site(SITES[name])
    partner = Site(PARTNERS[name]) if name in PARTNERS else None
    site.neighbour = partner.address if partner else ""
    try:
        page.goto(site.url)
        for step in clicks:
            page.click(step)
        scope = page.frame_locator(frame) if frame else page
        for field, value in fields:
            scope.locator(f"[name='{field}']").fill(value)
        scope.get_by_role("button", name=button, exact=True).last.click()
        scope.get_by_text(words).first.wait_for(timeout=10_000)
        holder = partner or site
        if len(holder.leads) != 1 or holder.leads[0]["vehicle"] not in NEW_VEHICLES[name]:
            return f"unexpected leads: {holder.leads}"
        return "ok"
    except Exception as error:  # report every site, even after one fails
        return f"{type(error).__name__}: {str(error).splitlines()[0]}"
    finally:
        site.close()
        if partner:
            partner.close()


def main() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        results = {}
        for name in SITES:
            page = browser.new_page()
            page.set_default_timeout(10_000)
            results[name] = walk(page, name)
            print(f"{name:12} {results[name]}", flush=True)
            page.close()
        browser.close()
    return 0 if all(r == "ok" for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
