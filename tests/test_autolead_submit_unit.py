"""Unit tests for confirmation rules, request matching and submit authorization."""

import pytest

from autolead.cli import EXIT_CODES, main
from autolead.config import Config, load_config
from autolead.confirm import Observation, Record, classify, new_items, read_text, redact
from autolead.models import SYNTHETIC_CONTACT, Blocked, Outcome
from autolead.safety import authorize_submission, parse_origin
from autolead.submit import body_matches

# --- Success wording ---------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Thank you, your inquiry has been received.",
    "Thank you for your message!",
    "Thanks for contacting us.",
    "Your request has been successfully submitted.",
    "Your message was sent.",
    "We have received your inquiry.",
    "We’ve received your request.",
    "Inquiry sent successfully",
])
def test_success_messages(text):
    assert read_text(text).successes == [text]


@pytest.mark.parametrize("text", [
    "Your request is being processed.",
    "Your message was not sent.",
    "We could not send your inquiry. Please try later",
    "Your request will be sent once approved.",
    "If your message has been received, you will get an email.",
    "Thank you for visiting.",
    "Send your inquiry today.",
    "Welcome",
])
def test_not_success_messages(text):
    assert read_text(text).successes == []


@pytest.mark.parametrize(("text", "reference"), [
    ("Confirmation number: SIM-1A2B3C4D", "SIM-1A2B3C4D"),
    ("Reference: AB-12345", "AB-12345"),
    ("Your reference number is 990011", "990011"),
    ("Ticket #REQ-7781", "REQ-7781"),
])
def test_references(text, reference):
    assert read_text(text).references == [reference]


@pytest.mark.parametrize("text", ["Reference our brochure", "Confirmation pending", "Call 555"])
def test_words_without_a_number_are_not_references(text):
    assert read_text(text).references == []


def test_only_new_items_count():
    assert new_items(["a", "a", "b"], ["a"]) == ["a", "b"]
    assert new_items(["a"], ["a"]) == []


# --- Verdicts ----------------------------------------------------------------

NOTHING = Observation()
SUCCESS = Observation(successes=["Your message was sent."])
ERRORS = Observation(errors=["Phone is invalid."])
SENT_OK = Record(True, response_status=200, final_status=200)


def test_confirmed_needs_send_success_status_and_new_message():
    assert classify(SENT_OK, NOTHING, SUCCESS)[0] == Outcome.CONFIRMED


@pytest.mark.parametrize(("record", "before", "after", "outcome"), [
    (SENT_OK, NOTHING, NOTHING, Outcome.SUBMISSION_UNCONFIRMED),  # 200 alone
    (SENT_OK, SUCCESS, SUCCESS, Outcome.SUBMISSION_UNCONFIRMED),  # stale
    (Record(False), NOTHING, SUCCESS, Outcome.ERROR),  # message, nothing sent
    (Record(False, refused=True), NOTHING, SUCCESS, Outcome.BLOCKED),
    (Record(True), NOTHING, SUCCESS, Outcome.SUBMISSION_UNCONFIRMED),  # no answer
    (Record(True, error="no_response"), NOTHING, SUCCESS, Outcome.SUBMISSION_UNCONFIRMED),
    (Record(True, 500, 500), NOTHING, SUCCESS, Outcome.SUBMISSION_UNCONFIRMED),
    (Record(True, 303, 500), NOTHING, SUCCESS, Outcome.SUBMISSION_UNCONFIRMED),
    (Record(True, 303, 403), NOTHING, NOTHING, Outcome.SUBMISSION_UNCONFIRMED),
    (Record(True, 404, 404), NOTHING, SUCCESS, Outcome.SUBMISSION_UNCONFIRMED),
    (Record(True, 403, 403), NOTHING, NOTHING, Outcome.BLOCKED),
    (Record(True, 422, 422), NOTHING, ERRORS, Outcome.VALIDATION_FAILED),
    (Record(True, 422, 422), NOTHING, NOTHING, Outcome.SUBMISSION_UNCONFIRMED),
    (SENT_OK, NOTHING, ERRORS, Outcome.VALIDATION_FAILED),
    (SENT_OK, NOTHING, Observation(successes=["ok"], errors=["bad"]),
     Outcome.SUBMISSION_UNCONFIRMED),
    (SENT_OK, NOTHING, Observation(references=["AB-1"]), Outcome.SUBMISSION_UNCONFIRMED),
])
def test_anything_less_is_not_confirmed(record, before, after, outcome):
    assert classify(record, before, after)[0] == outcome


def test_browser_validation_before_sending():
    assert classify(Record(False), NOTHING, NOTHING, invalid_fields=True)[0] == (
        Outcome.VALIDATION_FAILED)


def test_evidence_does_not_repeat_contact_details():
    text = f"{SYNTHETIC_CONTACT.email} {SYNTHETIC_CONTACT.phone}"
    assert redact(text) == "[redacted] [redacted]"


# --- Exact request matching --------------------------------------------------

FIELDS = (("name", "Test Lead"), ("note", "a\nb"), ("empty", ""))
BODY = "name=Test+Lead&note=a%0D%0Ab&empty="


def test_body_must_match_exactly():
    assert body_matches(BODY, FIELDS)
    assert body_matches("empty=&note=a%0Ab&name=Test%20Lead", FIELDS)
    assert body_matches(BODY + "&go=Send", FIELDS, ("go", "Send"))


@pytest.mark.parametrize("body", [
    None,
    "",
    BODY + "&extra=1",
    BODY.replace("Test", "Real"),
    "name=Test+Lead&note=a%0D%0Ab",  # a field missing
    BODY + "&name=Test+Lead",  # a field repeated
    '{"name": "Test Lead"}',
])
def test_different_body_is_refused(body):
    assert not body_matches(body, FIELDS)


# --- Authorization and command line ------------------------------------------


def test_submit_authorization_is_exact_and_local():
    origin = parse_origin("http://127.0.0.1:5055/")
    authorize_submission(origin, Config(authorized_submit_hosts=frozenset({"127.0.0.1:5055"})))
    with pytest.raises(Blocked, match="submission_not_authorized"):
        authorize_submission(origin, Config(authorized_hosts=frozenset({"127.0.0.1:5055"})))
    external = parse_origin("http://dealer.example/")
    with pytest.raises(Blocked, match="submission_not_authorized"):
        authorize_submission(
            external, Config(authorized_submit_hosts=frozenset({external.host_port})))


def test_nothing_submits_by_default(tmp_path):
    config = load_config(tmp_path / "none", environ={})
    assert config.submit_local is False
    assert config.authorized_submit_hosts == frozenset()


def test_submit_hosts_come_from_env_and_command_line(tmp_path):
    config = load_config(tmp_path / "none", environ={"AUTHORIZED_SUBMIT_HOSTS": "127.0.0.1:1"},
                         extra_submit_hosts=["127.0.0.1:2"])
    assert config.authorized_submit_hosts == {"127.0.0.1:1", "127.0.0.1:2"}


def test_form_test_and_submit_flags_cannot_be_combined(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["http://127.0.0.1:1/", "--form-test", "--submit-local"])
    assert stop.value.code == 2


def test_unconfirmed_has_its_own_exit_code():
    assert EXIT_CODES[Outcome.CONFIRMED] == 0
    assert EXIT_CODES[Outcome.SUBMISSION_UNCONFIRMED] == 7
