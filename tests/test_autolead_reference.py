"""Reference numbers in a confirmation page. A reference is report detail only: it
never decides whether a submission is confirmed.
"""

import pytest

from autolead.confirm import Observation, Record, classify, read_text
from autolead.models import Outcome


@pytest.mark.parametrize("reference", ["SIM-AFAEADFF", "SIM-AFAEADF1", "NGI-7300", "AB12345"])
def test_reference_is_captured(reference):
    seen = read_text(f"Thank you. Confirmation number: {reference}.")
    assert seen.references == [reference]


@pytest.mark.parametrize("text", [
    "Your reference is unavailable.",
    "Reference: pending",
    "Keep your confirmation e-mail.",
    "Confirmation number: Sim-Afaeadff",
    "Confirmation: ALL-SET-NOW",
    "Tracking REQUIRED",
])
def test_ordinary_words_are_not_references(text):
    assert read_text(text).references == []


def test_a_reference_alone_does_not_confirm():
    after = read_text("Confirmation number: SIM-AFAEADFF")
    record = Record(transmitted=True, response_status=200, final_status=200)
    assert classify(record, Observation(), after) == (
        Outcome.SUBMISSION_UNCONFIRMED, "no_confirmation_evidence")
