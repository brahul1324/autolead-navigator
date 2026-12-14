# Test Plan

## Test categories

Results from these are always reported separately.

| Category | Description | Real submission? | Status |
|---|---|---|---|
| Simulator | The test simulator behaves as documented | No | Implemented |
| Unit | Individual logic of the tool | No | Implemented |
| Discovery integration | The tool finding vehicles on local sites | No | Implemented |
| Submission integration | Submission rules on independent local fixtures | Local only | Implemented |
| Simulated end-to-end | The tool against the local simulator | Local only | Implemented |
| Offline form test | Find and fill the form with the network cut | No | Implemented (local) |
| Dry run, external | Same, on approved real sites | No | Pending |
| Authorized live | Environments with permission to submit | Yes | Pending |

## Simulator tests (implemented)

| File | Covers |
|---|---|
| `tests/test_simulator_http.py` | Routes, inventory and detail pages, form fields, valid and invalid submissions, confirmations, negative scenarios, isolation |
| `tests/test_simulator_browser.py` | Dropdown, JavaScript inventory, pop-up, iframe, required fields, slow pages, validation error, CAPTCHA (headless Chromium, non-loopback requests aborted) |

Run: `.\.venv\Scripts\python.exe -m pytest`

## Discovery tests (implemented)

| File | Covers |
|---|---|
| `tests/test_autolead_unit.py` | URL validation, authorization, configuration, link scoring, used and new classification |
| `tests/test_autolead_discovery.py` | All 15 scenarios, unfamiliar layouts, misleading links, redirects and origin boundaries, blocking pages, timeouts, errors, browser cleanup, CLI |
| `tests/fixture_sites.py` | Separate sites: JavaScript menu with image tiles; icon link with redirect and sections; misleading links |

| Scenarios | Expected discovery result |
|---|---|
| 1 to 9c | VEHICLE_FOUND |
| 10a | NOT_FOUND (`no_inventory_link`) |
| 10b | NOT_FOUND (`empty_inventory`) |
| 10c | BLOCKED (`captcha`) |

## Form tests (implemented)

| File | Covers |
|---|---|
| `tests/test_autolead_forms_unit.py` | Field roles and label variations, sensitive fields, dropdowns, consent, form scoring and exclusions, refusal to fill without isolation |
| `tests/test_autolead_forms.py` | All 15 scenarios, three independent layouts, iframe, ambiguity, decoy forms, unfillable fields, CAPTCHA, cross-origin frames and actions, requests triggered by typing, self-submitting pages, isolation, browser cleanup, CLI |
| `tests/fixture_forms.py` | Autocomplete-only layout among decoys; script-built table with ARIA; pop-up built from a div; hostile pages |

| Scenarios | Expected form-test result |
|---|---|
| 1 to 6, 8, 9a to 9c | FORM_READY |
| 7 | CONSENT_REQUIRED |
| 10a, 10b | NOT_FOUND |
| 10c | BLOCKED |

In every case: no lead, no POST, and no contact data in anything the server receives.

## Submission tests (implemented)

| File | Covers |
|---|---|
| `tests/test_autolead_submit_unit.py` | Success and non-success wording, verdict rules, exact request matching, submit authorization |
| `tests/test_autolead_submit.py` | Independent fixtures: success layouts, delayed and slow confirmation, stale and missing confirmation, timeout, dropped connection, redirects, rejection, script-handled forms, data sent while typing, unsafe form settings, consent, CAPTCHA, authorization, failures, browser cleanup |
| `tests/test_autolead_network.py` | Local addresses cannot skip the proxy, WebRTC packets, WebSocket, service and shared workers, beacon, POST without a permit |

## Security regression tests (implemented)

| File | Covers |
|---|---|
| `tests/test_autolead_security.py` | Exact received bytes; hidden fields, dropdowns and submit buttons; script-handled forms refused; competing requests; frames; delivery fields; failure and duplicate protection; the observer itself; sandbox; port 0 and redirects; destinations |
| `tests/observer.py` | Independent plain-socket observer; counts a request only when all of it arrived |

## Simulated end-to-end tests (implemented)

`tests/test_e2e_submission.py`: the full workflow, given only each scenario's
homepage URL. Counts are taken from the simulator.

| Scenarios | Expected outcome | POSTs | Leads |
|---|---|---|---|
| 1, 2, 3, 4a, 4b, 5, 6, 8 | CONFIRMED | 1 | 1 |
| 7 | CONSENT_REQUIRED | 0 | 0 |
| 9a | VALIDATION_FAILED | 1 | 0 |
| 9b | SUBMISSION_UNCONFIRMED | 1 | 0 |
| 9c | SUBMISSION_UNCONFIRMED | 1 | 1 |
| 10a, 10b | NOT_FOUND | 0 | 0 |
| 10c | BLOCKED | 0 | 0 |

## Reporting and ledger tests (implemented)

| File | Covers |
|---|---|
| `tests/test_autolead_reporting_unit.py` | Report schema, IDs and UTC times, failure categories, redaction, safe report folder, atomic writes, CSV formulas, metric denominators, environment separation, HTML injection, contact validation, ledger rules |
| `tests/test_autolead_reporting.py` | Real runs: report and log contents, early failures and crashes, no contact data in any file, screenshots, unchanged command output, totals against the simulator, dashboard in a real browser at phone width |
| `tests/test_autolead_ledger.py` | Second run refused, new test session, uncertain and rejected endings stay refused, reservation before sending, several kinds of damaged ledger, failure after sending, killed, restarted and simultaneous processes |

## Reliability tests and benchmark (implemented)

| Item | Covers |
|---|---|
| `tests/test_autolead_reliability.py` | Listings without a price and their limits, sub-section and "Next page" navigation and their bounds, other-origin next link, table rows, late-drawn pages, repeatable choice |
| `benchmark/run.py` | 10 acceptance and 16 safety sites through the real command line, checked from the dealership's side |
| `benchmark/walkthrough.py` | Each acceptance site works without the tool |
| `benchmark/performance.py` | 110 timed local runs |

## Pending

- Layouts written by someone other than the author of the rules.
- Dry runs on approved real sites.
- Authorized live submissions.

## Acceptance targets

- Employer: at least 7 successful submissions out of 10.
- Internal: 90% or higher on representative authorized environments.

A success requires a genuine submission confirmation. `VEHICLE_FOUND`, `FORM_READY`,
dry runs,
simulator tests and simulated submissions are not real dealership successes.
