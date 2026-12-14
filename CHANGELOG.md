# Changelog

## [Unreleased]

### External execution (implemented, switched off)

- `transport.py`: HTTPS only, through a local gateway that validates the host and
  every resolved address and connects to a checked address. Certificates checked.
- `--submit-external`; separate browse, fill and submit permissions from the scope
  file, fill checked again before typing; approved contact required.
- External runs cannot be repeated by changing `--test-session`.
- External form providers come from the scope file and need their own permissions.

### Phase 9: real-world compatibility (local verification only)

- New opt-in **compatibility mode** (`--compat`, `COMPATIBILITY_MODE=1`): scripts
  stay on; one JavaScript (`fetch`/XHR) or native request is allowed to the
  verified address with exactly the verified fields; click handlers no longer
  block; session and anti-forgery tokens accepted; neutral-name vehicle IDs
  accepted when they are the vehicle's own link ID. Strict mode unchanged.
- Authorized form providers on another address (`--authorize-form`), with their
  own submit permission and per-frame inspection.
- `scope.py`: written external-site policy (HTTPS, exact hosts, separate
  browse/fill/submit rights, approved contact). **Disabled** in code.
- Discovery: a "Used" section heading no longer hides new vehicles elsewhere on the
  page; a details page may be recognised by its inquiry form.
- Second, frozen benchmark (`benchmark/holdout_*`) with 10 sites and 6 safety
  cases; `benchmark.run` gains `--holdout` and `--compat`.
- Fixed: a confirmation reference with no digit was not copied into the report.
- Results: original 6/10 strict, 10/10 `--compat`; holdout 1/10 strict, 10/10
  `--compat`; safety 16/16 and 5/6.

### Final compatibility implementation

- Hidden fields that name the selected vehicle are sent without configuration.
- The form is inspected in an isolated browser world.
- Pages with a click handler outside the form are now refused.
- Confirmation is read only from the page that answered the submission.
- README shortened; internal preparation file removed.
- Benchmark acceptance with default settings: 1 of 10 before, 6 of 10 after.

### 2026-12-11: Phase 8A.1 targeted security closure

Details and evidence: [SECURITY_REMEDIATION.md](SECURITY_REMEDIATION.md).

- Hidden fields and named submit buttons are sent only if listed; the token and
  page-address rules are gone. Added `PERMITTED_SUBMIT_BUTTONS`.
- Fixed refusal of a dropdown showing a disabled placeholder.
- **Narrowed:** only plain HTML forms are submitted. Page scripts are switched off
  before verifying; forms submitted by script are refused.
- Reports separate attempted, answered, site-acknowledged and verified receipt.
- The test observer no longer counts an incomplete request as received.
- Sandbox verified headless and headed, and rechecked after each navigation.
- Compatibility: benchmark acceptance 8 of 10 with hidden fields listed, 1 of 10
  without.

### 2026-12-10: Phase 8A security remediation

Details and evidence: [SECURITY_REMEDIATION.md](SECURITY_REMEDIATION.md).

- S-01: the permitted payload is built from mapped fields and an explicit
  hidden-field policy (`payload.py`); body and headers are written by the tool.
  Added `PERMITTED_HIDDEN_FIELDS`.
- S-02: Chromium's sandbox is now on (it was off); added a check that proves it
  on Windows.
- S-03: port 0 is refused; redirect handling is central; a malformed redirect no
  longer crashes or hangs a run.
- S-04: `localhost` connects to `127.0.0.1`; data could previously reach another
  program listening on `::1`.
- BI-01: a beacon or an early script request can no longer use up the permit.
- BI-02: reports now say separately whether sending was attempted, answered and
  acknowledged; added an independent network observer for tests.

### 2026-12-09

- Phase 0: verified environment; created `.venv`; installed dependencies and
  Playwright Chromium; browser smoke test passed.
- Phase 1: initialized Git repository; added `.gitignore`, pinned
  `requirements.txt`, `.env.example` and project documentation.
- Phase 2: wrote the proposed architecture; added the local Flask dealership
  simulator (`simulator/`), its tests (`tests/`) and tool settings
  (`pyproject.toml`).
- Phase 3: added the `autolead` package: command line, access authorization,
  guarded browser, inventory and vehicle discovery, block detection; added unit
  and integration tests and unfamiliar test layouts; added `AUTHORIZED_HOSTS`;
  documented authorization before access and data sent while typing.
- Phase 4: added inquiry form detection (`forms.py`) and field mapping and
  offline filling (`filling.py`); added `--form-test`, `FORM_READY` and
  `CONSENT_REQUIRED`; the browser now has no direct network access and is sealed
  before typing; added form tests and independent form layouts.
- Phase 5: added controlled local submission (`submit.py`) and confirmation
  checking (`confirm.py`); added `--submit-local`, `--authorize-submit` and
  `AUTHORIZED_SUBMIT_HOSTS`; `CONFIRMED` and `SUBMISSION_UNCONFIRMED` are now
  produced; added submission, network safety and end-to-end tests.
- Phase 5 security fix: local addresses could skip the browser's dead-end proxy if
  a Playwright environment variable was set. The proxy now states this explicitly.
- Phase 5: removed the unused proposed settings `DRY_RUN` and `TEST_*` from
  `.env.example`.
- Phase 6: added JSON and CSV reports, structured logs, optional pre-typing
  screenshots and a read-only HTML dashboard (`--report-dir`, `--screenshots`,
  `python -m autolead.dashboard`).
- Phase 6: added a submission ledger that refuses to send the same inquiry again
  (`--test-session` for deliberate simulator repeats). **Behaviour change:**
  repeating a submission command now ends `BLOCKED`.
- Phase 6: test contact details can be set with `TEST_*`, fictional values only.
- Phase 6 polish: redesigned the dashboard (dark theme, summary cards, charts,
  searchable history, stage timeline, filtered CSV export, optional expected
  outcomes). Report format, command line and submission code are unchanged.
- Phase 7: added a local benchmark (10 acceptance and 16 safety sites),
  performance measurement and an acceptance report.
- Fixed: after a site answered "rejected" (400 or 422), a later run could send the
  same inquiry again. A sent inquiry now always stays on record.
- Discovery now follows a "new" sub-section and "Next page" links, accepts
  vehicle names without a price on new-inventory pages, reads table rows as one
  listing, waits for script-drawn details pages, and understands "Forename".

No real dealership has been contacted.
