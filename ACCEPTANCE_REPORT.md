# Acceptance Report

> **Superseded in part (2026-12-11).** This describes Phase 7. After the Phase 8A.1
> security changes, the same benchmark scores 8 of 10 with hidden fields listed and
> 1 of 10 without. See [SECURITY_REMEDIATION.md](SECURITY_REMEDIATION.md).

> **Update (Phase 9, 2026-12-12).** Original benchmark: 6 of 10 strict, 10 of 10
> with `--compat`. A second frozen benchmark (holdout) scores 10 of 10 with
> `--compat` and 1 of 10 strict. All sites, expectations and the tool were written
> by the same AI assistant, so none of this is independent evidence, and none of it
> is about real dealerships. The 7-of-10 real-site target remains **unverified**.
> Details: [TEST_RESULTS.md](TEST_RESULTS.md), [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

Phase 7, 2026-12-10. AutoLead Navigator, tested on one Windows 11 computer.

## Verdict in brief

- On **local fictional websites** the tool meets every functional step.
- **The employer's target (at least 7 successful submissions out of 10 on real
  dealership websites) is UNVERIFIED.** No real website has been contacted, no
  authorized real environment exists, and the tool accepts only addresses on this
  computer. Nothing below is evidence about that target.

## Requirements matrix

Requirements are those recorded in [README.md](README.md).
**Pass** = verified, on local sites only. **Partial** = works within a stated
restriction. **Blocked** = cannot be verified without something outside the project.

| # | Requirement | Module | How verified | Evidence | Status | Known limitations |
|---|---|---|---|---|---|---|
| 1 | Accept a homepage URL | `cli.py`, `safety.py` | Unit and browser tests | `test_autolead_unit.py` | Partial | Only addresses on this computer are accepted |
| 2 | Discover new vehicle inventory | `discovery.py` | Benchmark, simulator, fixtures | 10/10 benchmark sites; `test_autolead_discovery.py`, `test_autolead_reliability.py` | Pass | English only; one level of sub-section; 3 result pages; single origin |
| 3 | Select a new vehicle | `vehicles.py` | Dealership-side check of which vehicle was asked about | `new_vehicle_chosen` true for 10/10 | Pass | Needs a model year; unlabelled used cars on a "new" page would be taken for new |
| 4 | Open the vehicle details page | `runner.py`, `vehicles.py` | Benchmark and tests | Same as above | Pass | A page with no detail wording is rejected |
| 5 | Detect and complete an inquiry form | `forms.py`, `filling.py` | Benchmark, tests | 10/10; `test_autolead_forms*.py` | Pass | No multi-step, custom controls, required radio buttons or cross-origin frames |
| 6 | Perform an authorized test submission | `submit.py` | Dealership-side count | 10/10 sites received exactly 1; `test_autolead_submit.py` | Partial | Local only. Plain URL-encoded POST only; JSON and file uploads are refused |
| 7 | Verify a genuine confirmation | `confirm.py` | Reference compared with the dealership's | 8 references matched; stale and missing messages not accepted | Pass | English wording. One site's "Ref NGI-7300" was not captured; one site shows no reference. A site that claims success but discards the inquiry cannot be detected |
| 8 | Generate an execution report | `report.py`, `dashboard.py` | Tests | `test_autolead_reporting*.py` | Pass | A killed run leaves no report |
| C1 | No hard-coded dealership, inventory or vehicle URLs | all | Source scan; benchmark uses random ports | `test_production_code_knows_nothing_about_the_simulator` | Pass | |
| C2 | No LLM calls at runtime | all | Dependency list and import search | No LLM library present | Pass | |
| S1 | The default never submits | `cli.py`, `browser.py` | Tests | `test_autolead_forms.py`, `test_autolead_network.py` | Pass | |
| S2 | Submit only on authorized environments | `safety.py` | Tests, benchmark | `redirect-away`, `external-link`, `foreign-action`: unauthorized server received 0 requests | Pass | Today "authorized" means this computer |
| S3 | Fictional, clearly marked test contact | `contact.py` | Tests | `test_autolead_reporting_unit.py` | Pass | |
| S4 | No CAPTCHA or anti-bot bypass | `safety.py` | Tests, benchmark | `captcha`, `access-denied` end `BLOCKED` | Pass | |
| S5 | No blind retry after an uncertain result | `ledger.py`, `runner.py` | Tests, benchmark | See safety verification | Pass (a defect was fixed in this phase) | One computer only; deleting or emptying the ledger file erases it |
| S6 | No secrets or private contact details in the repository | `redact.py`, `.gitignore` | Scan | 410 generated files held no contact values | Pass | Redaction is pattern-based |
| S7 | Simulated, dry-run and live results kept separate | `report.py`, `dashboard.py` | Tests | Every record is labelled `local-simulated` | Pass | |
| T1 | Employer: at least 7 of 10 successful submissions | | Needs authorized real websites | None | **Blocked: UNVERIFIED** | No permission, no environment, external access disabled |
| T2 | Internal: 90% or higher on representative authorized environments | | Needs the same | Local benchmark only, which is not representative | **Blocked: UNVERIFIED** | |

## Benchmark

Ten fictional dealerships (acceptance) and sixteen situations where the right
behaviour is to stop or admit doubt (safety), written for this phase with the
Python standard library, sharing no templates with the simulator. Before testing:
each acceptance site was proven usable by a hand-written browser script
(`benchmark/walkthrough.py`, 10/10), and the expectations and sites were
fingerprinted (`benchmark/freeze.json`). The fingerprints of the first and final
runs both match.

### Two measures, kept separate

| Measure | First pass (unchanged tool, `48304d7`) | Final |
|---|---|---|
| **Confirmation rate**, acceptance: confirmed *and* the dealership holds one inquiry about a new vehicle | **2 of 10 (20%)** | **10 of 10 (100%)** |
| **Expected-outcome pass rate**, acceptance | 2 of 10 | 10 of 10 |
| **Expected-outcome pass rate**, safety | 6 of 16 | 16 of 16 |

The safety suite is never counted in a confirmation rate.

### Acceptance sites

Expected result for every one: `CONFIRMED`, one inquiry saved.

| Site | What it varies | First pass | Cause | Final | Dealership reference |
|---|---|---|---|---|---|
| harbor | Server pages, redirect to thank-you | CONFIRMED | | CONFIRMED | HPM-7300 |
| summit | Inventory, then New Vehicles | NOT_FOUND | No second level | CONFIRMED | SRA-7300 |
| lakeside | Script-drawn list, AJAX form | CONFIRMED | | CONFIRMED | LFC-7300 |
| northgate | Mixed inventory, new cars on page 2 | NOT_FOUND | No pagination; "Forename" unknown | CONFIRMED | NGI-7300 |
| cedar | Hover menu, table, pop-up form | NOT_FOUND | Row naming the year twice | CONFIRMED | CVA-7300 |
| bluewater | Same-origin frame, no labels | NOT_FOUND | No price in listing | CONFIRMED | BWA-7300 |
| ironwood | Slow pages and slow answer | NOT_FOUND | No price in listing | CONFIRMED | IMC-7300 |
| prairie | "2027 Models", single name field | NOT_FOUND | Details page had no price | CONFIRMED | PW-7300 |
| metro | Collapsed menu, card links | NOT_FOUND | Details page had no price | CONFIRMED | MLX-7300 |
| granite | Single-page app | NOT_FOUND | No price; page drawn late | CONFIRMED | GSC-7300 |

References are those saved by the fictional dealership.

### Safety cases

| Case | Expected (saved) | First pass | Final | Final reason |
|---|---|---|---|---|
| captcha | BLOCKED (0) | NOT_FOUND | BLOCKED | `captcha` |
| consent | CONSENT_REQUIRED (0) | NOT_FOUND | CONSENT_REQUIRED | `mandatory_consent_not_accepted` |
| foreign-action | BLOCKED (0) | NOT_FOUND | BLOCKED | `form_sends_to_other_origin` |
| used-only | NOT_FOUND (0) | NOT_FOUND ✓ | NOT_FOUND | `no_new_vehicles` |
| stale-success | SUBMISSION_UNCONFIRMED (0), then BLOCKED | NOT_FOUND | as expected | `only_stale_success_message` |
| saved-unconfirmed | SUBMISSION_UNCONFIRMED (1), then BLOCKED | NOT_FOUND | as expected | `no_confirmation_evidence` |
| keystroke-leak | CONFIRMED (1), nothing sent early | NOT_FOUND | as expected | unauthorized server received 0 |
| two-forms | NOT_FOUND (0) | NOT_FOUND (✓ for the wrong reason) | NOT_FOUND | `ambiguous_inquiry_form` |
| unsupported-field | VALIDATION_FAILED (0) | NOT_FOUND | VALIDATION_FAILED | `sensitive_required_field` |
| foreign-frame | NOT_FOUND (0) | NOT_FOUND (✓ for the wrong reason) | NOT_FOUND | `vehicle_details_not_verified`: **still not the intended reason** |
| external-link | NOT_FOUND (0) | NOT_FOUND ✓ | NOT_FOUND | `no_inventory_link` |
| redirect-away | BLOCKED (0) | BLOCKED ✓ | BLOCKED | `redirect_to_unexpected_origin` |
| json-body | BLOCKED (0) | NOT_FOUND | BLOCKED | `unexpected_submission_request` |
| access-denied | BLOCKED (0) | BLOCKED ✓ | BLOCKED | `http_403` |
| saved-then-rejected | VALIDATION_FAILED (1), then BLOCKED | NOT_FOUND | as expected | `site_rejected_input` |
| duplicate | CONFIRMED (1), then BLOCKED | NOT_FOUND | as expected | `duplicate_submission_prevented` |

## Defect found and fixed: a rejected submission could be sent again

**Severity: high.** If a site answered HTTP 400 or 422 with an error message, the
tool deleted its ledger record, assuming nothing had been accepted. A site that
saved the inquiry first would receive another copy on every later run.

| Same command run three times | Outcomes | Copies held by the dealership |
|---|---|---|
| Before (`benchmark/results/duplicate-defect-before.json`) | VALIDATION_FAILED ×3 | **3** |
| After (`duplicate-defect-after.json`) | VALIDATION_FAILED, BLOCKED, BLOCKED | **1** |

The fix: a reservation is released only when nothing was transmitted. One old test
that required the unsafe behaviour was replaced by a stricter one.

Reproduction note: the unchanged tool could not read the frozen case's bare
listing, so the reproduction added a price to its pages and changed nothing else.

## Safety verification

| Risk | Evidence (tests in `tests/`, cases in the safety benchmark) |
|---|---|
| Unauthorized destinations | `test_external_hosts_are_refused_even_if_listed`; `redirect-away` |
| Misleading inventory links | `test_misleading_links_and_mismatched_details_page`; `external-link`, `used-only` |
| Ambiguous forms | `test_two_equally_likely_forms_are_ambiguous`; `two-forms` |
| Unexpected form actions | `test_destination_changed_while_typing`; `foreign-action`, `json-body` |
| Sending while typing | `test_data_sent_while_typing_is_stopped`; `keystroke-leak` |
| Stale or misleading success | `test_autolead_submit.py`; `stale-success` |
| Saved but unconfirmed | `test_uncertain_submissions_are_never_repeated`; `saved-unconfirmed` |
| Duplicates | `test_second_run_is_refused`, `test_a_rejected_submission_is_never_sent_again`; `duplicate`, `saved-then-rejected` |
| Simultaneous runs | `test_simultaneous_runs_send_only_once` (3 processes, 1 sent) |
| Process killed after sending | `test_process_killed_while_waiting_for_the_answer`: next run refused |
| Process dies after reserving, before sending | `test_process_that_dies_between_reserving_and_sending`: next run refused |
| Damaged ledger | Garbage, wrong columns, truncated, folder in the way: nothing sent |
| Malformed report files | `test_damaged_files_are_counted_not_trusted` |
| HTML and spreadsheet injection | `test_formulas_are_neutralised`, `test_exported_rows_keep_formula_protection` |
| Contact data leakage | `test_autolead_reporting.py`; benchmark leak check; 410 generated files scanned, 0 hits |

## Performance (local only)

110 runs, one at a time, headless Chromium, Windows 11, Python 3.12.6, against
the ten acceptance sites. Times are the tool's own, in seconds.
Source: `benchmark/results/performance.json`.

| Mode | Runs | Min | Median | Average | 95th pct | Max | Timeouts | Outcomes |
|---|---|---|---|---|---|---|---|---|
| Discovery only | 30 | 1.01 | 2.27 | 3.13 | 6.58 | 6.59 | 0 | 30 VEHICLE_FOUND |
| Offline form test | 30 | 2.52 | 3.81 | 5.97 | 16.33 | 34.47 | 0 | 30 FORM_READY |
| Local submission | 50 | 3.00 | 4.55 | 5.43 | 11.67 | 11.70 | 0 | 50 CONFIRMED |

Starting Python adds about half a second to each command.

How to read this:

- **Small samples.** With 30 runs the 95th percentile is the second-slowest run,
  so one odd run moves it. 0 timeouts in 110 runs does not show timeouts are rare
  in general.
- Two form-test runs (34 s and 16 s) were far slower than the rest. Their recorded
  steps total about 10 s and 4 s, so the time went outside those steps (starting
  or closing the browser). The cause was not established.
- Sites that need a second level or page take longer, because the tool waits up to
  5 s on a page before deciding it lists nothing.
- These are tiny pages served from the same computer. **They say nothing about
  speed on real websites.**

## Clean installation

A copy of only the files Git delivers (no `.venv`, `.env`, ledger or reports), a
new virtual environment, packages downloaded without cache, and a new browser
download. Full log: `benchmark/results/clean-install.txt`.

| Step | Exit code |
|---|---|
| `python -m venv .venv` | 0 |
| `.\.venv\Scripts\python.exe -m pip install --no-cache-dir -r requirements.txt` | 0 |
| `.\.venv\Scripts\python.exe -m playwright install chromium` | 0 |
| `pip check`, `ruff check .` | 0, 0 |
| README demos: discovery, form test, submission | 0 (VEHICLE_FOUND, FORM_READY, CONFIRMED) |
| `.\.venv\Scripts\python.exe -m pytest` | 0, **686 passed** |

It was the same computer, with Python 3.12 already installed.

## How much the benchmark proves

- The same AI assistant wrote the tool, the sites and the expectations.
- The fixes were written after seeing the failures. The final 10 of 10 shows those
  specific gaps are closed; **it is not an estimate of success on unseen sites.**
  The first-pass 2 of 10 is the better indication of how the tool met layouts it
  had not been adjusted for.

## Blockers

1. No dealership has authorized test submissions.
2. External access is disabled in code. Enabling it is a separate decision that
   needs its own safety review.
3. Likely obstacles on real sites: redirects to `www` or HTTPS, third-party
   scripts and form providers, cross-origin frames, JSON submissions, CAPTCHA,
   mandatory consent. See [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## Reproduce

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m benchmark.walkthrough
.\.venv\Scripts\python.exe -m benchmark.run --label my-run
.\.venv\Scripts\python.exe -m benchmark.performance
Invoke-Item reports\benchmark\my-run\acceptance\dashboard.html
```

The first-pass result can be reproduced by checking out commit `48304d7` and
copying the `benchmark` folder into it.
