"""Scenario definitions. All dealerships and vehicles are fictional."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Vehicle:
    id: str
    name: str
    price: str


@dataclass(frozen=True)
class Field:
    name: str  # HTML name attribute (differs between dealerships)
    label: str
    kind: str  # first_name, last_name, full_name, email, phone, message, select, consent
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scenario:
    id: str
    number: str  # scenario number from the test plan
    title: str
    dealer: str
    expected: str  # outcome the future tool should report in submit mode
    fields: tuple[Field, ...]
    nav_label: str = "New Vehicles"
    inventory_slug: str = "new-vehicles"
    detail_slug: str = "vehicle"
    nav_style: str = "plain"  # plain | dropdown | none
    layout: str = "grid"  # grid | table | list | js | empty
    form_mode: str = "inline"  # inline | modal | iframe
    submit: str = "normal"  # normal | reject | server_error | unconfirmed | captcha
    slow: bool = False

    @property
    def positive(self) -> bool:
        return self.expected == "CONFIRMED"


NEW_VEHICLES = (
    Vehicle("aurelia-solstice", "2027 Aurelia Solstice", "$31,400"),
    Vehicle("norvik-trailhead", "2027 Norvik Trailhead", "$38,950"),
    Vehicle("zephyra-pulse", "2027 Zephyra Pulse EV", "$42,200"),
)

USED_VEHICLES = ("2019 Aurelia Dune", "2020 Norvik Fjord")

SPLIT_NAME = (
    Field("first_name", "First Name", "first_name"),
    Field("last_name", "Last Name", "last_name"),
    Field("email", "Email", "email"),
    Field("phone", "Phone", "phone"),
    Field("message", "Message", "message"),
)

FULL_NAME = (
    Field("name", "Your Name", "full_name"),
    Field("email_address", "Email Address", "email"),
    Field("telephone", "Phone Number", "phone"),
    Field("comments", "Comments", "message"),
)

SHORT_NAMES = (
    Field("fname", "First", "first_name"),
    Field("lname", "Last", "last_name"),
    Field("contactEmail", "E-mail", "email"),
    Field("contactPhone", "Mobile", "phone"),
    Field("msg", "Questions?", "message"),
)

EXTRA_REQUIRED = SPLIT_NAME + (
    Field("contact_method", "Preferred Contact Method", "select", ("Email", "Phone")),
    Field("timeframe", "Purchase Timeframe", "select", ("This week", "This month", "Later")),
    Field("consent", "I agree to be contacted about this inquiry", "consent"),
)

_ALL = (
    Scenario("standard", "1", "Standard navigation and inventory",
             "Maple Hollow Motors", "CONFIRMED", SPLIT_NAME),
    Scenario("dropdown", "2", "Inventory link inside a dropdown menu",
             "Copper Ridge Auto", "CONFIRMED", FULL_NAME,
             nav_label="New Inventory", inventory_slug="new-inventory", nav_style="dropdown"),
    Scenario("js-inventory", "3", "Inventory loaded by JavaScript",
             "Silverbrook Cars", "CONFIRMED", SHORT_NAMES,
             nav_label="Shop New", inventory_slug="shop-new", detail_slug="details", layout="js"),
    Scenario("layout-table", "4a", "Vehicles listed in a table",
             "Granite Peak Autos", "CONFIRMED", SHORT_NAMES,
             nav_label="Browse New Cars", inventory_slug="showroom", detail_slug="unit",
             layout="table"),
    Scenario("layout-list", "4b", "List layout with generic 'View Details' links",
             "Willow Creek Motors", "CONFIRMED", FULL_NAME,
             nav_label="New Models", inventory_slug="models", detail_slug="model",
             layout="list"),
    Scenario("modal", "5", "Inquiry form in a pop-up window",
             "Harbor Light Auto", "CONFIRMED", SPLIT_NAME, form_mode="modal"),
    Scenario("iframe", "6", "Inquiry form in a same-origin iframe",
             "Pinecrest Vehicles", "CONFIRMED", FULL_NAME, form_mode="iframe"),
    Scenario("required-fields", "7", "Extra required dropdowns and consent box",
             "Stonefield Motor Group", "CONFIRMED", EXTRA_REQUIRED),
    Scenario("slow", "8", "Slow-loading pages",
             "Lazy River Auto", "CONFIRMED", SPLIT_NAME, slow=True),
    Scenario("validation-error", "9a", "Server rejects every submission",
             "Redwood Gate Cars", "VALIDATION_FAILED", SPLIT_NAME, submit="reject"),
    Scenario("server-error", "9b", "Server fails during submission",
             "Foxglove Autos", "SUBMISSION_UNCONFIRMED", SPLIT_NAME, submit="server_error"),
    Scenario("unconfirmed", "9c", "Lead is saved but no confirmation is shown",
             "Quiet Harbor Motors", "SUBMISSION_UNCONFIRMED", SPLIT_NAME, submit="unconfirmed"),
    Scenario("no-inventory", "10a", "No new-inventory link anywhere",
             "Old Mill Used Cars", "NOT_FOUND", SPLIT_NAME, nav_style="none"),
    Scenario("empty-inventory", "10b", "New-inventory page has no vehicles",
             "Bluebird Auto", "NOT_FOUND", SPLIT_NAME, layout="empty"),
    Scenario("captcha", "10c", "Form protected by a simulated CAPTCHA",
             "Ironwood Motors", "BLOCKED", SPLIT_NAME, submit="captcha"),
)

SCENARIOS: dict[str, Scenario] = {scenario.id: scenario for scenario in _ALL}
