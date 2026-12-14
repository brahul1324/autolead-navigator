"""Synthetic test data."""

VALUES_BY_KIND = {
    "first_name": "Test",
    "last_name": "Inquiry",
    "full_name": "Test Inquiry",
    "email": "test.inquiry@example.com",
    "phone": "555-0100",
    "message": "TEST INQUIRY - automated test, please disregard.",
    "consent": "yes",
}


def valid_data(scenario) -> dict[str, str]:
    return {
        f.name: f.options[0] if f.kind == "select" else VALUES_BY_KIND[f.kind]
        for f in scenario.fields
    }
