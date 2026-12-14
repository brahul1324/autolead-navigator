# Architecture

Status: **Discovery, offline form testing, local submission with confirmation,
reporting, the dashboard and the submission ledger are implemented. Everything
works on local sites only.**

| Part | Status |
|---|---|
| Test simulator (`simulator/`) | Implemented |
| Discovery: URL to verified vehicle page | Implemented |
| Form detection, field mapping, offline filling | Implemented |
| Controlled submission and confirmation | Implemented, local sites only |
| Reports, logs, screenshots, dashboard | Implemented |
| Duplicate protection across runs | Implemented |

## 1. Principles

- Input is a dealership homepage URL. No hard-coded dealership, inventory or vehicle URLs.
- Deterministic rules only. Zero LLM calls at runtime.
- Synchronous Playwright, one browser, one site at a time.
- The default never submits.
- No access to a site, and no typing of contact details, without authorization.
- At most one submit click per run. Success only with positive evidence.

## 2. Modules

| Module | Responsibility | Status |
|---|---|---|
| `autolead/cli.py` | Parse arguments, print the result as JSON, set exit code | Implemented |
| `autolead/config.py` | Load authorized hosts, mode and time limits | Implemented |
| `autolead/models.py` | Outcomes, data classes, expected failures | Implemented |
| `autolead/safety.py` | URL validation, authorization, block detection | Implemented |
| `autolead/browser.py` | Browser lifecycle, network guard, isolation, timeouts | Implemented |
| `autolead/discovery.py` | Find the new-inventory page | Implemented |
| `autolead/vehicles.py` | Recognise vehicle listings, verify the details page | Implemented |
| `autolead/runner.py` | Run steps in order, turn endings into results | Implemented |
| `autolead/forms.py` | Find the inquiry form (inline, pop-up, iframe) | Implemented |
| `autolead/filling.py` | Map fields to synthetic values and fill them offline | Implemented |
| `autolead/submit.py` | The only code that clicks submit; one-use permit | Implemented |
| `autolead/freeze.py` | Strict mode: switches page scripts off before submitting; finds script-handled forms | Implemented |
| `autolead/confirm.py` | Decide what happened after submit | Implemented |
| `autolead/identifiers.py` | Recognise hidden fields that name the selected vehicle | Implemented |
| `autolead/trusted.py` | Inspect the form where page scripts cannot tamper (also inside frames from other sites) | Implemented |
| `autolead/scope.py` | Written permission for external sites: HTTPS, exact domains, separate rights | Implemented, access disabled |
| `autolead/transport.py` | The checking gateway: destination address validation, HTTPS only | Implemented, access disabled |
| `autolead/trace.py` | Collect stage timings and events during a run | Implemented |
| `autolead/redact.py` | Clean text and addresses before anything is saved | Implemented |
| `autolead/report.py` | Write JSON reports, logs and CSV | Implemented |
| `autolead/dashboard.py` | Build the read-only HTML dashboard | Implemented |
| `autolead/dashboard_assets.py` | The dashboard's styling and filter script | Implemented |
| `autolead/ledger.py` | Refuse to send the same inquiry twice | Implemented |
| `autolead/contact.py` | Accept only fictional contact settings | Implemented |

## 3. Execution flow

```
CLI -> config -> validate URL -> AUTHORIZED TO ACCESS? no -> BLOCKED (no browser)
    -> open guarded browser -> homepage -> [block check]
    -> find new inventory -> [block check] -> pick vehicle -> open details
    -> [block check] -> verify details page
    -> discovery mode: VEHICLE_FOUND, stop

--form-test:
    -> find inquiry form (may click a pop-up button) -> [block check]
    -> map fields (nothing typed)
       required field with no safe value -> VALIDATION_FAILED, nothing typed
    -> cut the network and verify
       cannot verify -> BLOCKED, nothing typed
    -> fill synthetic data -> discard the browser
    -> FORM_READY, or CONSENT_REQUIRED if a consent box is mandatory

--submit-local:
    -> AUTHORIZED TO SUBMIT? (checked before the browser opens) no -> BLOCKED
    -> discover -> find form -> [block check] -> map fields
       mandatory consent -> CONSENT_REQUIRED, nothing typed
    -> lock the network and verify
    -> fill synthetic data -> [block check] -> verify form, destination, contents
    -> reserve in the ledger  already there or unusable -> BLOCKED, nothing sent
    -> permit exactly one request -> click once -> verify confirmation
    -> record the result in the ledger
    -> discard the browser

--report-dir (any mode): JSON report, log, CSV and dashboard, also when a run stops early
```

## 4. Data models

(`models.py`, `config.py`)

```python
class Outcome(StrEnum):
    VEHICLE_FOUND                       # discovery mode succeeded
    FORM_READY                          # form-test mode; nothing sent
    CONSENT_REQUIRED; NOT_FOUND; BLOCKED; VALIDATION_FAILED; ERROR
    CONFIRMED; SUBMISSION_UNCONFIRMED   # submission mode
    DRY_RUN                             # reserved, never produced

Contact(first_name, last_name, email, phone, message)    # SYNTHETIC_CONTACT is fixed
RunResult(start_url, mode, environment, real_dealership_submission, outcome, reason,
          inventory_url, vehicle_url, vehicle_title, stages, form_location, field_mapping,
          filled_fields, consent_required, isolation, submission_attempts,
          requests_transmitted, duplicate_requests_blocked, submitted, confirmation,
          visited, blocked_requests, duration_s)
Config(authorized_hosts, headless, form_test, submit_local, authorized_submit_hosts,
       submit_timeout_s, confirm_wait_s, step_timeout_s, content_wait_s, run_timeout_s,
       contact, test_session, ledger_path)
```

`stages` shows how far a run got. Submission: `form_detected`, `fields_mapped`,
`network_locked`, `filled_while_locked`, `submission_verified`, `submit_clicked`.
`confirmation` holds the response status, new success and error messages, and the
reference number. `environment` is always `local-simulated`, because only local
addresses are accepted.

Run IDs, timestamps and stage timings are kept in `Trace`, not in `RunResult`, so
the command's JSON output did not change.

## 5. Interfaces

```python
load_config(env_path, extra_hosts, environ, extra_submit_hosts) -> Config
authorize_target(url, config) -> Origin            # raises Blocked
authorize_submission(origin, config)               # raises Blocked
detect_block(page, status) -> str | None
open_browser(config, origin, guard_type) -> ContextManager[Session]
Session.isolate()                                  # form test; raises Blocked
find_inventory(session, homepage) -> (inventory_url, list[Vehicle])
is_details_page_for(session, vehicle) -> bool
find_inquiry_form(session, vehicle_title) -> InquiryForm    # raises NotFound, Blocked
plan_fill(fields, contact) -> FillPlan             # no page access
fill_form(session, form, plan) -> list[str]        # refuses unless isolated or locked
lock_network(session)                              # submission; raises Blocked
prepare_submission(session, form, plan) -> Prepared   # raises Blocked, Invalid
submit_once(session, prepared)                     # one click per run
classify(record, before, after) -> (Outcome, reason)  # no page access
verify_confirmation(session, before) -> (Outcome, reason, evidence)
run(url, config, trace=None) -> RunResult
Ledger.reserve(keys, execution_id, session)        # raises Duplicate, Blocked
write_execution(folder, result, trace, config, exit_code) -> path
rebuild(folder) -> dashboard path                  # also rewrites the CSV
```

## 6. Component design

### CLI and configuration (implemented)

```
python -m autolead URL --authorize HOST:PORT [--form-test | --submit-local]
                       [--authorize-submit HOST:PORT] [--test-session NAME]
                       [--report-dir FOLDER [--screenshots]] [--headed] [--verbose]
python -m autolead.dashboard FOLDER
```

- Access is authorized by `--authorize` or `AUTHORIZED_HOSTS` (environment or `.env`).
- Submission is authorized by `--authorize-submit` or `AUTHORIZED_SUBMIT_HOSTS`,
  and happens only with `--submit-local`. Nothing is authorized by default.
- `--form-test` and `--submit-local` cannot be combined.
- Contact details default to fictional values. `TEST_*` settings may replace them
  with other fictional values; anything else ends the run before a browser opens.
- Exit codes: 0 VEHICLE_FOUND, FORM_READY or CONFIRMED, 1 NOT_FOUND, 2 usage
  mistake, 3 BLOCKED, 4 ERROR, 5 CONSENT_REQUIRED, 6 VALIDATION_FAILED,
  7 SUBMISSION_UNCONFIRMED.

### Three levels of authorization

| Action | Requires |
|---|---|
| Open any page | `host:port` authorized for access |
| Type into a form, nothing sent | Access, `--form-test`, form on that origin, verified isolation |
| Submit | Access, `--submit-local`, **and** `host:port` authorized for submission |

Being allowed to submit never follows from being allowed to browse. All three are
limited to `127.0.0.1` and `localhost`.

### Network isolation before typing (implemented)

Web pages can react to every keystroke: autosave, abandoned-form tracking and
analytics may send values although submit is never clicked. So the network is cut
**before** the first keystroke.

1. **The browser is given no direct network route.** Its proxy is a local black
   hole that accepts connections and forwards nothing, including for local
   addresses (`bypass: "<-loopback>"`). Pages load only because the guard
   fetches them itself, from the authorized origin, with GET or HEAD.
2. **Seal.** Before filling, the guard is sealed: every request is refused. There
   is no way to unseal it.
3. **Offline.** The browser context is also switched offline.
4. **Verify.** The page is asked to make a request after step 2 and again after
   step 3. If either succeeds, or the guard does not see the first, the run ends
   `BLOCKED` and nothing is typed.
5. **Discard.** The browser is closed after filling. Connectivity is never restored.

WebSockets are closed, service workers are blocked, and WebRTC is restricted by
browser setting so that it sends no direct UDP packets.

Against implicit submission: the tool never clicks a submit button or presses a
key, and a script installed before page scripts cancels submit events, Enter,
`form.submit()` and `requestSubmit()`. The sealed network is the real guarantee;
this script is a second layer.

### URL validation and navigation boundaries (implemented)

- Only `http` and `https`; no embedded user or password; no spaces or backslashes;
  port 0 is refused (it is not treated as "no port given").
- All parsing is in `safety.py`. Every redirect goes through one function,
  `redirect_target`; a malformed or off-origin `Location` is refused.
- Every connection goes through one method, `NetworkGuard.fetch`, which re-checks
  the origin and connects to the number `127.0.0.1`. `localhost` is never looked
  up, because it also means `::1`, where another program may be listening.
  Proxy settings on the computer are not used.
- **Phase 3 restriction:** only `127.0.0.1` and `localhost`, even if another host
  is listed. Lifting this needs an explicit decision in a later phase.
- One run is confined to one origin (scheme, host and port). All other requests
  are aborted and listed in `blocked_requests`.
- Only `GET` and `HEAD` are allowed. The single exception is the one permitted
  submission in `--submit-local` mode.
- Playwright does not pass server redirects to request handlers, so the guard
  fetches without following them and checks each destination before it is requested.
- WebSockets are closed, service workers and downloads are disabled, and Chromium
  cannot resolve non-local host names.

### Browser lifecycle (implemented)

- Playwright's Chromium with a new, empty context per run, never the user's Chrome.
- **Sandbox on, with no fallback.** Playwright disables Chromium's sandbox unless
  asked. `sandbox.py` can prove it on Windows, by reading the integrity level of
  each page process (untrusted or low; ordinary programs are medium). Any future
  access beyond this computer requires that proof (`require_isolation`).
- Context managers close the browser on every path, including errors.

### Homepage and inventory discovery (implemented)

1. Collect all links, including ones hidden in dropdown menus. If none look
   suitable, click menu buttons and look again.
2. Score link text, accessible name and address words. "new" 5; "inventory",
   "vehicles", "cars", "models", "showroom", "stock" 3; "shop", "browse" 1.
   Used or certified wording excludes a link; service, news, finance and similar
   words push it below the threshold.
3. Try up to five candidates, best first.
4. Accept a page only if it lists at least one new vehicle. Wait for JavaScript
   content up to `content_wait_s` (5 s).
5. If it lists none, look closer before the next candidate: links on it that say
   "new" (one level down only), then its "Next page" link (up to three pages of
   results). At most ten pages are opened, all on the authorized origin.
6. Otherwise `NOT_FOUND` with reason `no_inventory_link`, `empty_inventory`,
   `no_new_vehicles` or `no_vehicles_on_page`.

### Vehicle details discovery (implemented)

- For each link, read its surrounding block (a table row with one destination
  counts as one block). A listing needs a model year, and either:
  a price or "new"/"MSRP", with "new" stated by the listing or page heading; or
  a name shaped like "2027 Make Model" on a page whose headings say both "new" and
  vehicles, cars, inventory, models or stock.
- Skip used, pre-owned, certified and mileage-bearing listings, and whole pages
  headed as used.
- Take vehicles in page order. The details page must name the vehicle in a heading
  or title and show detail content (price, VIN, specifications, mileage, or
  inquiry wording). It is given up to `content_wait_s` to be drawn by scripts.
  Up to three are tried.

### Block detection (implemented)

HTTP 401, 403 or 429, CAPTCHA elements, or challenge and access-denied wording
end the run as `BLOCKED`. No retry and no bypass.

### Inquiry form detection (implemented)

- Reads `<form>` and `role="form"` elements in the page and same-origin iframes.
  Waits for forms built by JavaScript. If none is visible, clicks up to three
  buttons worded like "Check Availability" or "Request Info" (while no data has
  been typed).
- Excluded outright: search, login (or any password field), newsletter, finance,
  service, careers and trade-in forms, judged by headings, button text, form
  attributes and destination.
- A candidate needs an email or phone field, and a name or message field.
  Score: email 3, phone 2, name 2, message 2, inquiry wording 3, names the
  vehicle 2. Minimum 7.
- Rejected: two candidates within 2 points (`ambiguous_inquiry_form`), a form
  that sends to another origin (`BLOCKED`), cross-origin iframes (never read).

### Field mapping and completion (implemented)

- Each field is identified using, in order: `autocomplete`, input type, label,
  accessible name, `name`/`id`, placeholder.
- Synthetic values: Test, Lead, test.lead@example.com, 2025550100,
  "TEST LEAD - Technical assignment testing only. Please disregard."
- Hidden fields (including spam traps) are never filled. What they may *send* is
  decided by the payload policy below.
- Sensitive fields (password, SSN, birth date, income, card, licence) are never filled.
- Consent and marketing boxes are never ticked; pre-ticked ones are unticked.
  A mandatory one gives `CONSENT_REQUIRED`, with its label in `consent_required`.
- Optional dropdowns are left alone. Required ones get a neutral option:

| Dropdown topic | Acceptable options, best first |
|---|---|
| Contact method | Email, No preference, Any |
| Timeframe | Not sure, Just looking/browsing/researching, Undecided, Later |
| Any other | No preference, Not sure, Prefer not to say, Undecided |

- Any other required field with no safe value: `VALIDATION_FAILED`, nothing typed.
- After filling, each value is read back and checked with the browser's validation.

### Controlled submission (implemented)

Submission mode uses a separate guard class, `SubmissionGuard`. Discovery and form
tests use the plain `NetworkGuard`, which has no way to let a POST through.

Exactly one kind of submission is supported: **an ordinary HTML form that the
browser sends itself.** A form that needs JavaScript to submit is refused.

1. **Lock.** Before typing, the guard refuses every page request, including GET,
   and this is verified with a probe request. The browser is not set offline,
   because one request must later pass.
2. **Snapshot** the form: every control, its value and options, the destination,
   the buttons. This reading, the one used to map fields, and the final one run
   in an **isolated world** (`trusted.py`): same document, but the browser's own
   untouched functions, so a page that replaced `FormData` or `getAttribute`
   cannot misreport its form.
3. **Fill**, then wait briefly for the page to react.
4. **Freeze.** Pop-ups are closed and the page's JavaScript is switched off for
   the rest of the run (Chromium's `Emulation.setScriptExecutionDisabled`). The
   tool then checks that an event handler really no longer runs, in every frame.
5. **Verify** (any failure: nothing is sent): a real `<form>`; method POST;
   URL-encoded; no file fields; same-origin destination, unchanged since the
   snapshot; no new window; exactly one visible submit button that does not
   override the form; **no script that takes part in submitting**; typed values
   unchanged; no checkbox ticked; browser validation passes; no CAPTCHA; the
   payload policy below.
6. **Permit and click.** One request may pass, and only if it is a **navigation**
   made by the browser (never `fetch`, XHR, a beacon or a worker request), a POST
   to that exact URL, from that frame, with only ordinary browser headers,
   URL-encoded, with exactly the permitted fields. Then one click.
7. **Send once.** The guard records the transmission *before* sending. It writes
   the body and headers itself from verified values; the browser's bytes and
   headers are not forwarded. No retries; only same-origin 301, 302 and 303
   redirects are followed, with GET. A 307 or 308 would resend the data, so it is
   not followed.

#### Two modes

| | Strict (default) | Compatibility (`--compat`, `COMPATIBILITY_MODE=1`) |
|---|---|---|
| Page scripts during submission | Switched off for good | **Keep running** |
| Form sent by JavaScript | Refused (`script_handled_form`) | Supported (URL-encoded `fetch` or XHR) |
| Click handlers outside the form | Refused | Work normally |
| Who made the request | Proven by design: only a browser navigation is accepted | **Not proven.** Bounded instead (below) |
| Anti-forgery / session tokens | Refused unless listed | Accepted if named like a token, opaque, and unchanged since before typing |
| Vehicle ID under a neutral name (`v`, `x`, `p`) | Refused unless listed | Accepted if it is exactly the selected vehicle's own link ID and no other vehicle has it |
| Forms from an authorized provider's origin | Not supported | Supported (`--authorize-form`) |

**What bounds compatibility mode.** Everything that can reach the network still goes
through the guard, which lets one POST through, and only if it is to the verified
address, from the verified frame, URL-encoded, with exactly the verified fields (a
field added, removed or changed makes the guard refuse it), with ordinary headers or a
recognised anti-forgery header holding an opaque value. The guard writes the bytes it
sends; the page's own bytes are thrown away. So a page can cause at most the one
inquiry the tool verified to be sent to the address the tool verified, and no other
request leaves. What a page *can* do that strict mode would have prevented: choose the
moment, or send the verified inquiry from a timer or worker instead of the click.
The cost is paid in the evidence: a success message the page draws is the page's own
claim, reported as `site_acknowledged`, never as receipt.

Compatibility mode is not the default because it gives up the proof of who made the
request. Neither mode ever sends a second request, retries, ticks consent, or
bypasses a CAPTCHA.

#### Authorized form providers

Many dealerships put the inquiry form in an iframe from a lead provider. With
`--authorize-form HOST:PORT` (compatibility mode only) that origin may be read and
filled. Submitting there also needs `--authorize-submit` for it: permission to
browse, to fill and to submit stay separate, and a provider named as a form host
gets none of them for its own pages. The Origin and Referer the guard expects are
those of the frame the form is in. A frame from another site may run in its own
browser process; the form is then inspected through a debugging session of its own
(`trusted.open_session`).

#### External sites (`scope.py`, `transport.py`): implemented, switched OFF

A scope file lists, per exact host name, what may be done: browse, fill, submit
(each needs the one before), form-provider hosts, who approved it and when, and the
approved test email and phone. Enforced: HTTPS only, port 443, no wildcards or IP
addresses, no unknown settings.

`EXTERNAL_ACCESS_ENABLED` is `False`, so every external request is refused whatever
a scope file says. Switching it on is a deliberate code edit, not a setting.

How a request leaves when it is on:

1. The browser still has no network of its own. The guard fetches for it.
2. For an external site the guard's request client is pointed at a **gateway** on
   this computer (`transport.py`). It accepts only `CONNECT` to an approved host on
   port 443, so nothing can be sent in plain text.
3. The gateway looks the name up once, refuses it unless **every** address is
   public (no loopback, private, link-local, shared, multicast or translated
   ranges), and connects to a checked address. A second look-up cannot redirect it.
4. TLS runs end to end between the request client and the site, which checks the
   certificate against the host name. A run is refused if the environment disables
   that check.
5. Redirects are followed only within the same origin, as for local sites.

Permissions are checked before the browser starts, fill permission again against
the form's own frame just before typing, and submit permission again for a form
provider before sending. Typing or sending at a real site also requires the contact
email and phone to be exactly the approved ones. The browser must prove it is
sandboxed (`require_isolation`).

A real inquiry is never sent twice for the same site and email: a new
`--test-session` name does not reset this for external sites. External runs are
reported under `<report-dir>/external/` as JSON and a log; the dashboard and CSV
summary describe local runs only.

#### Why the request can be attributed in strict mode (`freeze.py`)

Two requests with the same content and headers cannot be told apart afterwards, so
the design removes every other possible sender instead:

| Could something else send it? | Why not |
|---|---|
| A page script, timer or event handler | Page JavaScript is off |
| A web worker (it keeps running) | A worker cannot make a navigation request |
| A pop-up window | Closed before the freeze |
| A request already on its way | Arrives before the permit exists, and is refused |

This rests on Chromium behaving as described (tested with Chromium 159). It is not
a cryptographic proof of origin.

A form is `script_handled_form` if the browser lists a `submit` or `formdata`
handler on the form, its ancestors, the document or the window, or a mouse, touch
or key handler on the form or its button, or a `click` handler anywhere outside
it (ancestors, document, window). Such a handler might validate, record consent or
send; its effect cannot be known, so even a harmless one causes refusal. Delegated
handlers for other events are **not** detected.

#### Payload policy (`payload.py`)

The permitted fields are built by the tool, not read from the page at send time.
Nothing is permitted because of how it looks.

| Field | May be sent |
|---|---|
| Mapped by the tool | Exactly the value it typed or selected (a selected option must have existed before typing) |
| Hidden field that names the selected vehicle | Without setup, if both tests below pass |
| Any other hidden field | **Only** if listed in `PERMITTED_HIDDEN_FIELDS`, as `name` (an identifier or token: no spaces or `@`) or `name=exact value`. Never contact details |
| Submit button with a name | **Only** if listed in `PERMITTED_SUBMIT_BUTTONS` as `name=value` |
| Other visible field | Only as empty |
| Dropdown the tool did not touch | Only an empty choice. A disabled placeholder sends nothing, as in a browser |
| Ticked box or radio button | Never |
| Two fields with one name | Never |

Anything added, removed, renamed or changed since the snapshot is refused.

**Vehicle identifiers** (`identifiers.py`). Both must hold:

1. The field name is about a vehicle: built from `vin`, `vehicle`, `veh`, `vid`,
   `stock`, `inventory`, `unit`, `car`, `model` or `listing`, optionally with
   `id`, `no`, `number`, `ref` or `code`.
2. The value is corroborated by something other than the form: the last part (or a
   vehicle parameter) of the inventory link the tool followed, or a labelled VIN or
   stock number on the vehicle page (only when the page shows exactly one).

A value with no digit must additionally be in the link, with all its words in the
selected vehicle's name and not all in any other listed vehicle's name.

#### What a result says about delivery

Four different statements, each stronger than the one before:

| Report field | Meaning |
|---|---|
| `requests_transmitted` / `transmission_attempted` | 1. A send was **attempted** |
| `http_response_received` | 2. Some **HTTP response** arrived |
| `site_acknowledged` | 3. The site **showed** a new success message. Its own claim |
| `receiver_receipt` | 4. Proof from the receiving side. Always `not_verified`: the tool has no way to get it |

Only the receiving side can verify receipt. Tests do that with an independent
observer (`tests/observer.py`) that counts a request only when all of it arrived;
the benchmark does it by reading what the fictional dealership stored.

Mandatory consent ends the run as `CONSENT_REQUIRED` before anything is typed.

### Duplicate prevention

- **Within one run:** one click (`submit_once` refuses a second call), one permit
  (it cannot be replaced), one transmission. Further identical-address POSTs are
  refused and counted in `duplicate_requests_blocked`. Nothing is retried.
- **Across runs:** the submission ledger, below.

### Submission ledger (implemented)

A SQLite file, `.autolead/ledger.db` in the project folder, ignored by Git.

**Duplicate key:** test session + contact email + target. The target is stored
twice: the dealership start page, and the address the form sends to. A match on
either refuses the inquiry, so another vehicle at the same dealership, or another
route to the same form, is also refused. `localhost` and `127.0.0.1` are treated
as the same, and query strings are ignored. Only SHA-256 hashes are stored.

| When | Ledger |
|---|---|
| Just before the click | Reserved, in one locked transaction |
| Confirmed | Kept as `confirmed` |
| Sent, result unclear (timeout, 5xx, 403, no message, crash) | Kept as `unconfirmed` |
| Certainly nothing sent | Released |
| Server answered 400 or 422 with error messages | Kept as `unconfirmed`: it may have saved the inquiry anyway |
| Process killed after reserving | Stays `reserved`, which also refuses |
| Ledger damaged, locked or unwritable before sending | `BLOCKED`, nothing sent |
| Ledger cannot be updated after sending | The reservation stays |

`BEGIN IMMEDIATE` makes check-and-reserve one step, so of several simultaneous
runs only one can send. `--test-session NAME` is part of the key: a new name is
the deliberate way to repeat a simulator test. Nothing is ever retried.

### Confirmation verification (implemented)

Only one document is read: the page that **replaced the form** in its own window or
frame, after the server answered the authorized submission. Text in other frames
never counts, and a reply that loads no new page cannot confirm anything. The old
page is read just before the click, and only text that is new counts.

| Observed | Outcome |
|---|---|
| Sent, successful response, **new** success sentence, no new errors | `CONFIRMED` |
| Not sent: browser refused an invalid field | `VALIDATION_FAILED` |
| Not sent: something other than the verified submission was attempted | `BLOCKED` |
| Not sent: no request at all | `ERROR` |
| Response 401, 403 or 429 | `BLOCKED` (it was sent) |
| Response 400 or 422 with error messages, or new error messages | `VALIDATION_FAILED` |
| Timeout, dropped connection, 5xx, unfollowed redirect | `SUBMISSION_UNCONFIRMED` |
| No success sentence, an old one, or success and errors together | `SUBMISSION_UNCONFIRMED` |

An HTTP 200, a changed address or a click is never enough. Sentences containing
words such as "not", "once", "if" or "will be" are not treated as success. A
reference number is recorded as supporting evidence but is not enough by itself.
If anything fails after transmission, the result is `SUBMISSION_UNCONFIRMED`.

## 7. Outcome states

| Outcome | Meaning | Anything sent? | Safe to rerun? |
|---|---|---|---|
| `VEHICLE_FOUND` | **Intermediate.** New vehicle page verified | No | Yes |
| `FORM_READY` | **Intermediate.** Form filled offline with synthetic data | No | Yes |
| `CONSENT_REQUIRED` | A person must give consent | No | Yes |
| `NOT_FOUND` | No inventory, vehicle or unambiguous inquiry form | No | Yes |
| `ERROR` | Unexpected failure | No | Yes |
| `VALIDATION_FAILED` | A value cannot be filled safely, or was refused | Check `submitted` | After fixing the cause |
| `BLOCKED` | CAPTCHA, access denied, authorization or unsafe form | Check `submitted` | No bypass; needs a person |
| `CONFIRMED` | The site **showed** a success message (not proof it saved anything) | Yes, once | No, it would send again |
| `SUBMISSION_UNCONFIRMED` | May have been received | Possibly | **No. Check manually first.** |
| `DRY_RUN` | Reserved, never produced | - | - |

Only `CONFIRMED` is a success. A simulated `CONFIRMED` is not a real dealership
submission.

## 8. Error handling and timeouts

- Implemented: 15 s per page, 5 s waiting for content, 15 s for the answer to a
  submission, 5 s for a confirmation, 120 s per run. Nothing is retried.
- Each expected failure has a reason code. Unexpected exceptions are caught in
  `runner.py`, so one site cannot crash the program.

## 9. Logging and evidence (implemented)

Saved only with `--report-dir`.

- `logs/<id>.jsonl`: one JSON event per line with time, level, stage and details:
  stage start and end, inventory links considered with their scores, why the
  vehicle and form were chosen, ledger result, outcome, failure category and what
  to do about it.
- `screenshots/<id>.png`: only with `--screenshots`, only of the vehicle page,
  taken before anything is typed, with input boxes masked. No picture of a filled
  form and no browser trace is ever saved.
- **Redaction** (`redact.py`) is applied to everything written: the contact values,
  any email address or phone number, passwords and tokens, URL query values and
  fragments, embedded credentials and control characters. Text is length-limited.
- Website text is only ever data: escaped in HTML, and prefixed with `'` in CSV if
  a spreadsheet could read it as a formula.
- The report folder must be empty or already a report folder. It gets its own
  `.gitignore`. Artifact names come only from validated execution IDs. Files are
  written to a temporary file and then renamed, so none is ever half-written.
- A reporting failure prints a warning and never changes the outcome or exit code.

## 10. Reporting (implemented)

### JSON report, schema version 1

| Key | Contents |
|---|---|
| `schema_version`, `execution_id` | 1; UTC time plus random hex, unique per run |
| `started_at`, `finished_at`, `duration_s` | UTC with `+00:00` |
| `environment`, `mode`, `real_dealership_submission` | `local-simulated`; `discovery`, `form_test` or `submit_local`; false |
| `outcome`, `reason`, `exit_code` | Same as the command line |
| `failure` | `category` and `diagnostic`, or null |
| `target` | `start_url` |
| `stages` | List of `name`, `status` (completed, stopped, failed), `reason`, `duration_s` |
| `discovery` | `inventory_url`, `vehicle_url`, `vehicle_title`, `pages_visited` |
| `form` | `location`, `field_mapping` (no values), `filled_field_count`, `consent_required` |
| `submission` | `attempts`, `requests_transmitted`, `may_have_been_received`, `transmission_attempted`, `http_response_received`, `site_acknowledged`, `receiver_receipt`, `confirmation` |
| `safety` | `isolation_verified`, requests refused or blocked, self-submissions prevented |
| `duplicate_protection` | `status`, `test_session`, earlier run if refused, `repeat_requests_blocked` |
| `contact_source` | `default` or `configured`; never the values |
| `artifacts` | Relative paths of the JSON, log and screenshot |

### CSV

One row per run: execution_id, started_at, finished_at, duration_s, environment,
mode, outcome, reason, failure_category, submission_attempts,
requests_transmitted, http_response_received, site_acknowledged,
receiver_receipt, repeat_requests_blocked, duplicate_protection,
confirmation_reference, vehicle_title, vehicle_url, start_url,
real_dealership_submission.

### Dashboard

One self-contained HTML file built from the JSON reports.

- Summary cards, a result donut, exact outcome counts, run durations, average time
  per stage, failure explanations, safety counts and a searchable history with a
  stage timeline for each run.
- Filters by environment and mode; the history also by result and free text.
  Discovery, form-test and submission figures are never mixed, and environments
  are never added together. Every percentage shows its denominator: confirmed out
  of all submission runs, and out of runs that sent something.
- Runs are grouped so a deliberate stop is not shown as a fault:

| Group | Meaning |
|---|---|
| Successful | `CONFIRMED`, `VEHICLE_FOUND`, `FORM_READY` |
| Safety stop | Consent, bot protection, authorization, duplicate, unsafe form or settings |
| Needs checking | `SUBMISSION_UNCONFIRMED` |
| Not completed | Nothing suitable found, or input rejected |
| Unexpected failure | `ERROR`, or the ledger could not be used |

- **Expected outcomes** are shown only if the report folder has an
  `expectations.json` of `{"<execution id>": "<OUTCOME>"}`. Only listed runs are
  counted. The tool never creates this file.
- Export: the full `executions.csv`, or just the rows currently shown (the same
  formula-safe rows, joined in the browser).
- Unreadable report files are counted and announced. No forms, nothing that can
  start a run, nothing loaded from anywhere; the Content Security Policy allows
  only the page's own script.

## 11. Testing strategy

| Level | What | Status |
|---|---|---|
| Simulator tests | The simulator behaves as documented | Implemented |
| Unit tests | URL checks, authorization, scoring, classification, field mapping | Implemented |
| Discovery integration | The tool against every scenario and unfamiliar layouts | Implemented |
| Form integration | Detection, offline filling and isolation | Implemented |
| Submission integration | Submission rules against independent local fixtures | Implemented |
| Network safety | Ways data might leave the browser | Implemented |
| End-to-end, simulated | Full workflow including submission, all 15 scenarios | Implemented |
| Reporting | Schemas, redaction, injection, paths, metrics, dashboard in a browser | Implemented |
| Ledger | Restart, simultaneous processes, failures, uncertain results | Implemented |
| Dry run, external | Only on sites approved for access | Planned |
| Authorized live | Only where submission permission exists | Planned |

The tool must not read the simulator's `/_sim/leads` page or scenario code.
Only tests may use them, to check that a reported `CONFIRMED` is true.

To reduce tuning to the simulator, `tests/fixture_sites.py` holds separately
written layouts, and `tests/fixture_forms.py` separate form layouts. Truly independent layouts are still needed before measuring reliability.

## 12. Technology

Python 3.12, Playwright (Chromium), Flask (simulator only), Pytest,
pytest-playwright, Ruff. No new dependencies are proposed.
