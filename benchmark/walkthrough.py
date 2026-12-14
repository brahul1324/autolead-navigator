"""Prove each acceptance site works for a person, without using the tool at all.

    python -m benchmark.walkthrough

The clicks are written out by hand for each site. Nothing here is available to
the tool. If this fails, the website is broken and its benchmark result means
nothing.
"""

import sys

from playwright.sync_api import sync_playwright

from benchmark.acceptance_sites import NEW_VEHICLES, SITES
from benchmark.server import Site

# Links and buttons a person clicks, then (field name, value) pairs, the send
# button, and words that appear afterwards.
SCRIPTS = {
    "harbor": (["text=New Cars", "text=2027 Kestrel Tidewater LX"],
               ["customer_first", "customer_last", "customer_email"], "Send Inquiry",
               "Thank you for your inquiry"),
    "summit": (["text=Inventory", "text=New Vehicles", "text=View Details >> nth=0"],
               ["first", "last", "mail", "tel"], "Request Information",
               "received your request"),
    "lakeside": (["text=Shop New", "text=2027 Mirelle Cove"], ["f1", "f2", "f3"],
                 "Contact Dealer", "received your message"),
    "northgate": (["text=Browse Inventory", "text=Next page", "text=2027 Falkner Estate"],
                  ["forename", "surname", "email"], "Send enquiry", "enquiry has been sent"),
    "cedar": (["hover:text=Vehicles", "text=Shop New", "text=2027 Tamsin Grove details",
               "text=Request a Quote"], ["full_name", "email_address"], "Get My Quote",
              "quote request has been received"),
    "bluewater": (["text=New Models", "figcaption >> text=2027 Pellan Wave"],
                  ["given", "family", "contact_email"], "Send message", "message has been sent"),
    "ironwood": (["text=New Inventory", "text=2027 Sable Timber 4WD"], ["x1", "x2", "x3", "x4"],
                 "Check Availability", "Thank you for contacting us"),
    "prairie": (["text=2027 Models", "text=2027 Vantor Mesa XL"], ["who", "reach", "help"],
                "Submit", "submitted successfully"),
    "metro": (["[aria-label='Open menu']", "text=New Arrivals", "text=2027 Lumen Aria GT"],
              ["contact[first]", "contact[last]", "contact[email]"], "Submit enquiry",
              "enquiry has been received"),
    "granite": (["text=New Inventory", "text=See this vehicle >> nth=0"],
                ["fname", "lname", "email"], "Send inquiry", "inquiry has been submitted"),
}


def walk(page, name: str) -> str:
    clicks, fields, button, words = SCRIPTS[name]
    site = Site(SITES[name])
    try:
        page.goto(site.url)
        for step in clicks:
            if step.startswith("hover:"):
                page.hover(step.removeprefix("hover:"))
            else:
                page.click(step)
        scope = page.frame_locator("iframe") if name == "bluewater" else page
        for field in fields:
            value = "walk@example.com" if any(
                k in field for k in ("email", "mail", "reach", "f3", "x3")) else "Walk Test"
            scope.locator(f"[name='{field}']").fill(value)
        scope.get_by_role("button", name=button, exact=True).click()
        scope.get_by_text(words).first.wait_for(timeout=10_000)
        if len(site.leads) != 1 or site.leads[0]["vehicle"] not in NEW_VEHICLES[name]:
            return f"unexpected leads: {site.leads}"
        return "ok"
    except Exception as error:  # report every site, even after one fails
        return f"{type(error).__name__}: {str(error).splitlines()[0]}"
    finally:
        site.close()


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
