# AutoLead Navigator

Given only a dealership homepage URL, AutoLead Navigator finds the new-vehicle
inventory, opens a vehicle, fills its inquiry form with clearly marked test data,
submits it once (only when you allow it) and reports whether the website confirmed
it. No LLM is called at runtime, and no dealership addresses are hard-coded.

**Status: verified on local practice websites only. It has never been run against a
real dealership.** Support for approved external sites is implemented but switched
off in code.

## Requirements and where they stand

| Requirement | Status |
|---|---|
| Accept a homepage URL, with no hard-coded dealership addresses | Done |
| Discover new inventory and select a new vehicle | Done on local sites |
| Complete and submit a clearly identified test inquiry in an authorized environment | Done on local sites |
| Report whether the site confirmed it | Done on local sites |
| No LLM calls at runtime | Done |
| At least 7 successful submissions out of 10 dealership websites, with no manual steps | **Unverified**: no real site has been tested |

## Setup (Windows PowerShell)

Requires Python 3.12. Run these in the project folder.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

## Run it

Start the included practice website in one terminal:

```powershell
.\.venv\Scripts\python.exe -m simulator
```

Then, in a second terminal:

```powershell
# 1. Find a new vehicle (default: nothing is typed or sent)
.\.venv\Scripts\python.exe -m autolead http://127.0.0.1:5055/d/standard/ --authorize 127.0.0.1:5055

# 2. Also fill the form with the network cut off (nothing is sent)
.\.venv\Scripts\python.exe -m autolead http://127.0.0.1:5055/d/modal/ --authorize 127.0.0.1:5055 --form-test

# 3. Submit one test inquiry
.\.venv\Scripts\python.exe -m autolead http://127.0.0.1:5055/d/standard/ --authorize 127.0.0.1:5055 --submit-local --authorize-submit 127.0.0.1:5055
```

Submitting needs all three of `--authorize`, `--submit-local` and
`--authorize-submit`. The same inquiry is never sent twice; to repeat a practice
run, add `--test-session another-name`.

Other options: `--compat` (forms sent by JavaScript), `--headed` (watch the
browser), `--verbose`, `--report-dir reports\demo` (JSON, CSV, logs, dashboard),
`--screenshots`. Settings can also be placed in `.env` (copy `.env.example`).

| Outcome | Meaning | Exit code |
|---|---|---|
| CONFIRMED | Sent once, and the website said it was received | 0 |
| VEHICLE_FOUND, FORM_READY | The non-submitting modes succeeded | 0 |
| NOT_FOUND | No inventory, vehicle or clear inquiry form | 1 |
| BLOCKED | Not authorized, CAPTCHA, access denied or unsupported form | 3 |
| ERROR | Failed; nothing was sent | 4 |
| CONSENT_REQUIRED | A person must accept consent; nothing was sent | 5 |
| VALIDATION_FAILED | A value could not be filled or was rejected | 6 |
| SUBMISSION_UNCONFIRMED | May have been received. **Check before running again** | 7 |

`CONFIRMED` is the website's claim. The tool cannot check that anything was saved.

### Two modes

The default **strict** mode switches page scripts off before submitting and refuses
forms sent by JavaScript, so it can show who made the request. **Compatibility**
mode (`--compat`) lets scripts run and still allows exactly one request, to the
verified address with exactly the verified fields, but it cannot prove the page did
not choose when to send it. Details: [ARCHITECTURE.md](ARCHITECTURE.md).

### External sites (switched off)

`EXTERNAL_ACCESS_ENABLED` in `autolead/scope.py` is `False`, so every external
address is refused. Change it only after specific sites have been approved in
writing. Then copy `scope.example.json` to `scope.json`, list each exact host with
its browse, fill and submit permissions, approver and test contact, set the same
contact as `TEST_EMAIL` and `TEST_PHONE` in `.env`, and run with
`--scope scope.json`, adding `--form-test` or `--submit-external` as needed.
Transport is HTTPS only, with certificate and destination-address checks.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest              # about 25 minutes; needs openssl (in Git for Windows)
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m benchmark.run --label my-run --compat   # use a new label each time
```

Latest results, on one Windows 11 computer, local websites only:

| Check | Strict | `--compat` |
|---|---|---|
| Original benchmark: 10 practice dealerships | 6 of 10 | 10 of 10 |
| Original benchmark: 16 situations to stop in | 16 of 16 | 16 of 16 |
| Holdout benchmark: 10 further dealerships | 1 of 10 | 10 of 10 |
| Holdout benchmark: 6 situations to stop in | 4 of 6 | 5 of 6 |

Test suite (both modes): 1049 passed, 0 failed.

The one `--compat` holdout miss (`double-send`) sent exactly one inquiry and
reported `SUBMISSION_UNCONFIRMED` where `CONFIRMED` was expected. The expectation
was not changed.

**How to read these numbers.** Both benchmarks' sites and expected results were
fixed in advance (`benchmark/freeze.json`, `benchmark/holdout_freeze.json`), but
they were written for this project **by the same AI assistant that wrote the
tool**, and some fixes were made after seeing which sites failed. They are not
independent evidence and say nothing reliable about real dealership websites.

## Limitations

- No real website has been contacted; external access is switched off.
- In external mode, content from other hosts (CDN scripts, widgets) is blocked
  unless listed as a form provider, so real pages may not fully work. A redirect to
  another host, such as to a `www.` address, is refused.
- Consent boxes are never ticked and CAPTCHAs are never bypassed, so sites that
  require either cannot be completed.
- No multi-step forms, custom controls, required radio buttons or JSON submissions.
- Verified on one Windows 11 computer and one browser version. External runs require
  Windows for the sandbox check.

Full list: [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## How this was built

This project was developed with an AI coding assistant (Claude Code, by Anthropic):
the code, tests, practice websites, benchmarks and documents were written with it,
working to the project owner's instructions and review. The assistant is a
development tool only; the program itself calls no AI service.

This copy was exported from the development repository without its internal working
notes and Git history. In saved logs under `benchmark/results/`, the local project
folder path was replaced by `<project>`; nothing else in the evidence was changed.
Older documents and logs describe earlier stages, and their figures are superseded
by the table above.

## Documentation

| File | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Design |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | Limits and risks |
| [TEST_PLAN.md](TEST_PLAN.md) | What is tested |
| [TEST_RESULTS.md](TEST_RESULTS.md) | Results actually obtained |
| [SECURITY_REMEDIATION.md](SECURITY_REMEDIATION.md) | Security findings and fixes |
| [ACCEPTANCE_REPORT.md](ACCEPTANCE_REPORT.md) | Earlier acceptance testing |
| [CHANGELOG.md](CHANGELOG.md) | History of changes |
