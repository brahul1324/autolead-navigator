# Test Results

Only tests that were actually run are recorded here.

## Environment checks

### 2026-12-09: Phase 0 browser smoke test

Headless Chromium loaded in-memory HTML. No website was visited.

| Check | Result |
|---|---|
| Python | 3.12.6 |
| Chromium | 159.0.8154.6 |
| Page title equals `AutoLead Smoke Test` | Pass |
| Body text equals `Browser is working` | Pass |
| Exit code | 0 |
| `pip check` | No broken requirements found |

This confirms the environment works. It does not test any application feature.

## Simulator tests

These check the test simulator only, not the automation tool.

### 2026-12-09: Phase 2

| Run | Command | Result | Exit code |
|---|---|---|---|
| 1 | `.\.venv\Scripts\python.exe -m pytest -v` | 99 passed, 1 failed | 1 |
| 2 (after fix) | `.\.venv\Scripts\python.exe -m pytest -q` | **100 passed**, 1 warning | 0 |
| Ruff | `.\.venv\Scripts\python.exe -m ruff check simulator tests` | All checks passed | 0 |

- Run 1 failure: `test_javascript_inventory_appears_after_loading`. The test's
  heading selector matched two headings. Fixed in the test with an exact match.
- Warning: `PytestRemovedIn10Warning`, raised by the installed pytest-playwright
  plugin's `base_url` fixture, not by project code.
- Manual startup check: `python -m simulator` listened on `127.0.0.1:5055` only;
  the index and all 15 scenario homepages returned HTTP 200; server then stopped.

## Application tests (the tool)

All against local sites. No real dealership was ever contacted.

### 2026-12-09: Phase 3

| Run | Result | Exit code |
|---|---|---|
| Baseline before changes (simulator tests) | 100 passed | 0 |
| First run of new tests | 106 passed, 1 failed | 1 |
| Full suite after fix | 207 passed, 1 warning | 0 |
| Ruff, first run | 1 line too long | 1 |

Final verification:

| Category | Command | Result | Exit code |
|---|---|---|---|
| Tool unit | `pytest tests/test_autolead_unit.py` | 60 passed | 0 |
| Tool integration | `pytest tests/test_autolead_discovery.py` | 47 passed | 0 |
| Simulator | `pytest tests/test_simulator_http.py tests/test_simulator_browser.py` | 100 passed | 0 |
| Full suite | `pytest` | 207 passed | 0 |
| Ruff | `ruff check .` | All checks passed | 0 |
| Dependencies | `pip check` | No broken requirements | 0 |

The failure: an expired run time limit was reported as `page_timeout`, because
the Windows clock returned the same value twice. Fixed in `browser.py`.

### 2026-12-09: command-line discovery against the simulator (port 5056)

| Scenario | Outcome | Reason | Seconds |
|---|---|---|---|
| standard | VEHICLE_FOUND | details_page_verified | 1.12 |
| dropdown | VEHICLE_FOUND | details_page_verified | 1.09 |
| js-inventory | VEHICLE_FOUND | details_page_verified | 1.97 |
| layout-table | VEHICLE_FOUND | details_page_verified | 1.08 |
| layout-list | VEHICLE_FOUND | details_page_verified | 1.06 |
| modal | VEHICLE_FOUND | details_page_verified | 1.08 |
| iframe | VEHICLE_FOUND | details_page_verified | 1.12 |
| required-fields | VEHICLE_FOUND | details_page_verified | 1.11 |
| slow | VEHICLE_FOUND | details_page_verified | 7.24 |
| validation-error | VEHICLE_FOUND | details_page_verified | 1.11 |
| server-error | VEHICLE_FOUND | details_page_verified | 1.09 |
| unconfirmed | VEHICLE_FOUND | details_page_verified | 1.11 |
| no-inventory | NOT_FOUND | no_inventory_link | 5.75 |
| empty-inventory | NOT_FOUND | empty_inventory | 0.78 |
| captcha | BLOCKED | captcha | 0.77 |

Without `--authorize`: BLOCKED (`unauthorized_host`), no pages visited.
Leads recorded by the simulator afterwards: none.

### 2026-12-09: Phase 4

| Run | Result | Exit code |
|---|---|---|
| Baseline before changes | 207 passed | 0 |
| Ruff, first run on new code | 4 style errors (fixed) | 1 |
| New form tests, first run | 117 passed | 0 |
| Full suite | 324 passed | 0 |
| Ruff | All checks passed | 0 |

By category:

| Category | Files | Tests |
|---|---|---|
| Simulator | `test_simulator_http.py`, `test_simulator_browser.py` | 100 |
| Tool unit | `test_autolead_unit.py` (60), `test_autolead_forms_unit.py` (73) | 133 |
| Tool integration | `test_autolead_discovery.py` (47), `test_autolead_forms.py` (44) | 91 |

Command-line form test against the simulator (port 5056):

| Scenario | Outcome | Form | Fields filled |
|---|---|---|---|
| standard | FORM_READY | inline | 5 |
| dropdown | FORM_READY | inline | 4 |
| js-inventory | FORM_READY | inline | 5 |
| layout-table | FORM_READY | inline | 5 |
| layout-list | FORM_READY | inline | 4 |
| modal | FORM_READY | modal | 5 |
| iframe | FORM_READY | iframe | 4 |
| required-fields | CONSENT_REQUIRED | inline | 7 |
| slow | FORM_READY | inline | 5 |
| validation-error | FORM_READY | inline | 5 |
| server-error | FORM_READY | inline | 5 |
| unconfirmed | FORM_READY | inline | 5 |
| no-inventory | NOT_FOUND | none | 0 |
| empty-inventory | NOT_FOUND | none | 0 |
| captcha | BLOCKED | none | 0 |

Leads recorded by the simulator afterwards: none.

### Network isolation evidence

| Test | Observed |
|---|---|
| Page sends data on every keystroke (fetch, POST, keepalive, XHR, beacon, image, script, stylesheet, prefetch, iframe, WebSocket, service worker, pop-up) | Test server received none of these requests |
| Page calls `submit()`, `requestSubmit()`, clicks its button and fakes Enter | No submission received; attempts counted as prevented |
| Page navigates away while being typed into | Nothing received |
| Guard removed entirely, then the browser asked to load a local page | Load failed, connection went to the black hole, server received nothing |
| Offline mode lifted after sealing | Request still refused |
| Isolation check forced to fail | BLOCKED, filling never called |

### 2026-12-09: Phase 5

| Run | Result | Exit code |
|---|---|---|
| Baseline before changes | 324 passed | 0 |
| End-to-end submission tests, first run | 23 passed | 0 |
| Other new tests, first run | 138 passed, 1 failed | 1 |
| Ruff after fix | 1 line too long (fixed) | 1 |
| Full suite, final | **486 passed** | 0 |
| Ruff, final | All checks passed | 0 |
| `pip check` | No broken requirements | 0 |

The failure: a self-submitting page was correctly stopped (one POST received), but
the count of prevented attempts was read after the page had been replaced, so it
showed 0. Fixed in `runner.py`.

By category:

| Category | Files | Tests |
|---|---|---|
| Simulator | `test_simulator_http.py` (91), `test_simulator_browser.py` (9) | 100 |
| Tool unit | `test_autolead_unit.py` (60), `test_autolead_forms_unit.py` (73), `test_autolead_submit_unit.py` (56) | 189 |
| Tool integration | `test_autolead_discovery.py` (47), `test_autolead_forms.py` (44), `test_autolead_submit.py` (61), `test_autolead_network.py` (22) | 174 |
| End-to-end, simulated submission | `test_e2e_submission.py` | 23 |

## Simulated submission results (not real dealership submissions)

### 2026-12-09: command line against the simulator (port 5056)

| Scenario | Outcome | Reason | Exit | Sent | New leads | Seconds |
|---|---|---|---|---|---|---|
| standard | CONFIRMED | new_success_message | 0 | 1 | 1 | 3.03 |
| dropdown | CONFIRMED | new_success_message | 0 | 1 | 1 | 3.06 |
| js-inventory | CONFIRMED | new_success_message | 0 | 1 | 1 | 4.03 |
| layout-table | CONFIRMED | new_success_message | 0 | 1 | 1 | 3.05 |
| layout-list | CONFIRMED | new_success_message | 0 | 1 | 1 | 3.05 |
| modal | CONFIRMED | new_success_message | 0 | 1 | 1 | 4.55 |
| iframe | CONFIRMED | new_success_message | 0 | 1 | 1 | 3.05 |
| required-fields | CONSENT_REQUIRED | mandatory_consent_not_accepted | 5 | 0 | 0 | 1.52 |
| slow | CONFIRMED | new_success_message | 0 | 1 | 1 | 13.11 |
| validation-error | VALIDATION_FAILED | site_rejected_input | 6 | 1 | 0 | 2.52 |
| server-error | SUBMISSION_UNCONFIRMED | server_error | 7 | 1 | 0 | 7.56 |
| unconfirmed | SUBMISSION_UNCONFIRMED | no_confirmation_evidence | 7 | 1 | 1 | 7.56 |
| no-inventory | NOT_FOUND | no_inventory_link | 1 | 0 | 0 | 6.06 |
| empty-inventory | NOT_FOUND | empty_inventory | 1 | 0 | 0 | 1.03 |
| captcha | BLOCKED | captcha | 3 | 0 | 0 | 1.02 |

Total leads saved by the simulator: 9. Before these, on `standard`: the default
mode, `--form-test`, and `--submit-local` without `--authorize-submit` (BLOCKED)
each saved no lead.

## Network safety findings (Phase 5)

| Check | Observed |
|---|---|
| Guard removed, environment variable `PLAYWRIGHT_DISABLE_FORCED_CHROMIUM_PROXIED_LOOPBACK` set, **before fix** | **Gap:** the local server received the request, bypassing the black hole |
| Same, after adding `bypass: "<-loopback>"` | Server received nothing (`127.0.0.1` and `localhost`) |
| WebRTC pointed at a local UDP listener | No packet received. An unprotected browser did send one (control) |
| WebSocket, service worker, shared worker, beacon, POST | Server received none of the attempted data |
| POST from a locked page without a permit | Not transmitted |

The variable was not set on this machine, so earlier results were not affected.

## Phase 6: reporting, dashboard and ledger

### 2026-12-09: test runs

| Run | Result | Exit code |
|---|---|---|
| Baseline before changes | 486 passed (504 s) | 0 |
| New unit tests, first run | 108 passed | 0 |
| Ledger, reporting and end-to-end tests, first run | 61 passed | 0 |
| Full suite, final | **632 passed** (694 s) | 0 |
| Ruff, final | All checks passed | 0 |
| `pip check` | No broken requirements | 0 |

During development Ruff reported one over-long line (fixed). One Phase 5 test,
which asserted that a second run sends again, was replaced because the ledger now
refuses it.

By category:

| Category | Files | Tests |
|---|---|---|
| Simulator | `test_simulator_http.py` (91), `test_simulator_browser.py` (9) | 100 |
| Tool unit | `test_autolead_unit.py` (60), `test_autolead_forms_unit.py` (73), `test_autolead_submit_unit.py` (56), `test_autolead_reporting_unit.py` (108) | 297 |
| Tool integration | `test_autolead_discovery.py` (47), `test_autolead_forms.py` (44), `test_autolead_submit.py` (61), `test_autolead_network.py` (22), `test_autolead_ledger.py` (21), `test_autolead_reporting.py` (17) | 212 |
| End-to-end, simulated submission | `test_e2e_submission.py` | 23 |

### 2026-12-09: reporting demonstration (simulated, port 5056)

12 command-line runs saved to `reports/demo`.

| Mode | Scenario | Outcome | Exit | Requests sent |
|---|---|---|---|---|
| discovery | standard | VEHICLE_FOUND | 0 | 0 |
| form test | modal | FORM_READY | 0 | 0 |
| submit | standard | CONFIRMED | 0 | 1 |
| submit | modal | CONFIRMED | 0 | 1 |
| submit | iframe | CONFIRMED | 0 | 1 |
| submit | required-fields | CONSENT_REQUIRED | 5 | 0 |
| submit | validation-error | VALIDATION_FAILED | 6 | 1 |
| submit | server-error | SUBMISSION_UNCONFIRMED | 7 | 1 |
| submit | unconfirmed | SUBMISSION_UNCONFIRMED | 7 | 1 |
| submit | no-inventory | NOT_FOUND | 1 | 0 |
| submit | captcha | BLOCKED | 3 | 0 |
| submit, repeated | standard | BLOCKED (duplicate) | 3 | 0 |

| Cross-check | Result |
|---|---|
| Leads saved by the simulator | 4 (standard, modal, iframe, unconfirmed) |
| Reports: confirmed | 3, each reference found in the simulator |
| Reports: requests sent (JSON and CSV) | 6 |
| Generated files scanned for contact values | 36 files, no match |
| Dashboard at 360 px width | No horizontal scrolling |

### 2026-12-10: dashboard redesign

Only the dashboard changed, so the affected tests were run, not the full suite.
The last full run was 632 passed, on commit `31c30eb`.

| Run | Result | Exit code |
|---|---|---|
| Dashboard and report unit tests | 134 passed | 0 |
| `test_autolead_reporting_unit.py`, `test_autolead_reporting.py`, `test_autolead_network.py` and the no-simulator-knowledge check | **175 passed** (138 s) | 0 |
| Ruff | All checks passed | 0 |
| `pip check` | No broken requirements | 0 |

The browser tests cover search, result and mode filters, opening a run with the
keyboard, both CSV downloads, and no sideways scrolling at 1280, 768, 390 and
320 px.

Accuracy check on the 12 demonstration reports: a separate script recounted the
raw JSON and compared it with the text on screen (summary cards, submission
figures, outcome counts, median durations, history length): 0 mismatches. No
expectations file exists for them, so no pass rate is shown.

## Phase 7: reliability and acceptance (2026-12-10)

All local. Details in [ACCEPTANCE_REPORT.md](ACCEPTANCE_REPORT.md).

| Run | Result | Exit code |
|---|---|---|
| Full suite before changes, commit `48304d7` | 659 passed (744 s) | 0 |
| Full suite after changes | **686 passed** (788 s) | 0 |
| Full suite in a clean installation | **686 passed** (830 s) | 0 |
| Benchmark, first pass, unchanged tool | Acceptance 2 of 10; safety 6 of 16 | 1 |
| Benchmark, final | Acceptance 10 of 10; safety 16 of 16 | 0 |
| Performance | 110 runs, expected outcome in all, 0 timeouts | 0 |

One earlier benchmark attempt produced no results because of a bug in the
benchmark runner (the tool never ran); its log is kept in `benchmark/results/`.

| Category | Result |
|---|---|
| Dry run, external | Not run |
| Authorized live | Not run |

Real dealership access and submissions to date: none.

## Security remediation

### 2026-12-10: Phase 8A

Local only. Details: [SECURITY_REMEDIATION.md](SECURITY_REMEDIATION.md).

| Run | Command | Result | Exit code |
|---|---|---|---|
| Existing submission and network tests after the fix | `pytest tests/test_autolead_submit.py tests/test_autolead_submit_unit.py tests/test_autolead_network.py` | 139 passed | 0 |
| New security tests, first run | `pytest tests/test_autolead_security.py` | 91 passed, 3 failed | 1 |
| New security tests, after fixes | same | 97 passed (3 tests added) | 0 |
| Full suite | `python -m pytest -q -p no:randomly` | 783 passed, 1 warning, 970 s | 0 |
| Lint | `ruff check .` | All checks passed | 0 |
| Dependencies | `pip check` | No broken requirements | 0 |
| Benchmark | `python -m benchmark.run --label phase8a` | Acceptance 10/10, safety 16/16 | 0 |

The three first-run failures: the permit signal could overtake an earlier request
(a real defect in the first version of the BI-01 fix); `Location: http://` was
accepted as the current page; and one refusal gave a different reason code than
expected. All three were fixed in the code.

## Phase 8A.1 targeted security closure

### 2026-12-11: local runs only

| Run | Result | Exit code |
|---|---|---|
| Reproductions on the unchanged baseline | Defects reproduced (`before-defects.txt`) | 0 |
| First run of existing submission tests after the change | 53 passed, 8 failed (expected: behaviour deliberately narrowed) | 1 |
| Submission tests after updating those 8 | 61 passed | 0 |
| First run of rewritten security tests | 140 passed, 1 failed (a mistake in the test) | 1 |
| Full suite: `python -m pytest -q` | 832 passed, 1 warning, 1083 s | 0 |
| `ruff check .` (after formatting two evidence scripts) | All checks passed | 0 |
| `pip check` | No broken requirements found | 0 |
| Race measurements, baseline and new, 80 runs each | New: no competitor ever sent | 0 |
| Sandbox check, headless and headed | 10 of 10 checks verified | 0 |
| Benchmark `phase8a1-default` | Acceptance **1 of 10**, safety 16 of 16 | 1 |
| Benchmark `phase8a1-allowlist` | Acceptance **8 of 10**, safety 16 of 16 | 1 |

Benchmark exit code 1 means some cases did not match the frozen expectations.
All results are simulated. Details: [SECURITY_REMEDIATION.md](SECURITY_REMEDIATION.md).

## Final compatibility implementation

Local runs only. Baseline `f331aaf`. Evidence in `security_evidence/final/` and
`benchmark/results/`.

| Run | Result | Exit code |
|---|---|---|
| Submission tests after the change | 61 passed | 0 |
| Security tests, first run | 139 passed, 2 failed: one real flaw (a generic address word accepted as a vehicle ID), one outdated expectation | 1 |
| New compatibility tests, after fixes | 48 passed | 0 |
| Full suite: `python -m pytest -q` | 879 passed, 1 existing warning, 1154 s | 0 |
| Benchmark `final-default` (digit required in every ID) | Acceptance 3 of 10, safety 16 of 16 | 1 |
| Benchmark `final-compat` (final code) | Acceptance **6 of 10**, safety 16 of 16 | 1 |

Both benchmark runs used default settings, with no hidden-field list. Before this
work the default result was 1 of 10 (`phase8a1-default`). The frozen files have
unchanged fingerprints. The four failures: `lakeside` and `cedar` (form sent by
script), `granite` (click handler on the document), `ironwood` (vehicle ID in a
field named `v`).

## Phase 9: compatibility mode, form providers, external-site policy

All runs are local and simulated. No real website was contacted. Evidence in
`security_evidence/phase9/` and `benchmark/results/p9-*`. Baseline `bb568bb`; the
holdout benchmark was frozen in `57bfd68`, before any Phase 9 code ran.

| Run | Result | Exit code |
|---|---|---|
| New tests (compat mode, scope policy), first run | 103 passed, 1 failed (my test wrongly expected CONFIRMED when a page awaits a refused duplicate; test corrected, not the tool) | 1 |
| Full suite, first run on the new code | 982 passed, 2 failed, 1 warning, 1243 s | 1 |
| - failure 1: `test_header_rules[change6-False]` | Real defect: the Cookie header was allowed in strict mode. Fixed: allowed only in `--compat` | |
| - failure 2: `test_e2e_submission.py::test_scenario[iframe]` | The submission was sent once and saved; the report lacked the reference number. Not reproduced in 8 reruns alone, nor in the final run. **Cause not proven**; strict-mode confirmation code was not changed. Could be a timing weakness under load | |
| Full suite, final code | **984 passed, 0 failed, 1 warning, 1247 s** | 0 |
| `ruff check .` | All checks passed | 0 |
| `pip check` | No broken requirements | 0 |
| Benchmark `p9-original-strict` | Acceptance **6 of 10**, safety 16 of 16 | 1 |
| Benchmark `p9-original-compat` | Acceptance **10 of 10**, safety 16 of 16 | 0 |
| Benchmark `p9-holdout-strict` | Acceptance **1 of 10**, safety 4 of 6 | 1 |
| Benchmark `p9-holdout-compat` | Acceptance **10 of 10**, safety **5 of 6** (`double-send` failed) | 1 |
| Frozen fingerprints (line endings ignored) | All 7 files match (4 original, 3 holdout) | 0 |

**The `double-send` case.** Frozen expectation: `CONFIRMED`. Actual:
`SUBMISSION_UNCONFIRMED (no_confirmation_evidence)`. Request evidence: the site's
observer saw exactly one `POST /send` and saved one inquiry; the unauthorized
neighbour saw nothing; the tool received HTTP 200 but the page never showed a success
message, because the page's own awaited second request was the one the guard refused
as a duplicate. The tool reported only what it saw. The expectation and the
confirmation rules were not changed; the case is counted as failed.

Notes: the original benchmark results of `10 of 10` were reached after the failing
sites were known, so they are not independent. The first holdout run was made before
two discovery rules were added (see KNOWN_LIMITATIONS.md); only the final results are
saved in `p9-*`. The first holdout `--compat` runs in the scratch directory were
single-site smoke tests, not recorded here.

### Phase 9 regression closure

| Failure in the 982/2 run | Root cause | Correction |
|---|---|---|
| `test_header_rules[change6-False]` | The Cookie header had been allowed in strict mode as well | Allowed only in `--compat` |
| `test_scenario[iframe]` | The simulator's random reference was `SIM-AFAEADFF` (no digit; about 1 in 2,500). The reference pattern required a digit. Not a timing problem | Also accept an all-capitals hyphenated code. A reference is report detail and never decides `CONFIRMED` |

The "cause not proven" note above is superseded. The `p9-*` benchmark results were
produced **before** the Cookie correction, so all four were run again on the final code.

| Run on the final code | Result | Exit code |
|---|---|---|
| Reference, submission, end-to-end, security and compat tests | 294 passed | 0 |
| Full suite: `python -m pytest -q` | **995 passed, 0 failed, 1 warning, 1214 s** | 0 |
| `p9c-original-strict` | Acceptance 6 of 10, safety 16 of 16 | 1 |
| `p9c-original-compat` | Acceptance 10 of 10, safety 16 of 16 | 0 |
| `p9c-holdout-strict` | Acceptance 1 of 10, safety 4 of 6 | 1 |
| `p9c-holdout-compat` | Acceptance 10 of 10, safety 5 of 6 (`double-send`, as above) | 1 |
| Frozen fingerprints | 7 of 7 match | 0 |
| `ruff check .`, `pip check` | Passed, no broken requirements | 0 |

## External execution (switched off; local HTTPS fixtures only)

Baseline `e109f52`. No real website or public address was contacted. Tests replace
the name look-up and the final connection so that `.test` names reach TLS servers on
this computer; address validation, certificate checking, the gateway, permissions
and the sandboxed browser are real. External access is switched on only inside
each test. Evidence: `security_evidence/external/`, `benchmark/results/ext-*`.

| Run | Result | Exit code |
|---|---|---|
| New external tests, first complete run | Failures: gateway refusals were reported as the site's `http_403` (real defect, fixed), and one test-fixture mistake | 1 |
| `tests/test_autolead_external.py`, after fixes | 53 passed; one more test added (environment proxy settings), passed | 0 |
| Full suite: `python -m pytest -q` | **1049 passed, 0 failed, 1 warning, 1333 s** | 0 |
| `ruff check .`, `pip check` | Passed, no broken requirements | 0 |
| `ext-original-strict` | Acceptance 6 of 10, safety 16 of 16 | 1 |
| `ext-original-compat` | Acceptance 10 of 10, safety 16 of 16 | 0 |
| `ext-holdout-strict` | Acceptance 1 of 10, safety 4 of 6 | 1 |
| `ext-holdout-compat` | Acceptance 10 of 10, safety 5 of 6 (`double-send`, as before) | 1 |
| Frozen fingerprints | 7 of 7 match | 0 |
