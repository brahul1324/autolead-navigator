# Phase 8A.1: Targeted Security Closure

Date: 2026-12-11. Baseline: `6440a680559e4c09a8bb04e3b3cd952c20bdd3ac`.

Follows the independent review of Phase 8A (below). Local fictional sites only, one
Windows 11 computer, no real contact details. Evidence:
[`security_evidence/phase8a1/`](security_evidence/phase8a1/).

## Summary

| Task | Reproduced on the baseline | Status |
|---|---|---|
| 1. Strict payload policy | Yes, seven cases | Fixed |
| 2. Request attribution | Yes: a competing request won 70 of 70 hostile runs | Fixed for the one supported kind of form; others are refused |
| 3. Accurate reporting | Yes: wording and fields overstated | Fixed |
| 4. Network observer | Yes: 7 of 100 body bytes counted as received | Fixed |
| 5. Sandbox verification | Not a defect: verification gap | Verified headless and headed |

**Main cost:** the frozen acceptance benchmark falls from 10 of 10 to **8 of 10**
with its hidden fields explicitly permitted, and **1 of 10** with default settings.

## 1. Strict payload policy

| Reproduced on the baseline (`before-defects.txt`) | Now |
|---|---|
| Any value accepted for a field named `token` | `hidden_field_not_permitted` |
| Any hidden field accepted if its value appeared in the page address | `hidden_field_not_permitted` |
| A *visible* field accepted for the same reason | `unexpected_field_value` |
| The hidden-field allowlist also opened visible fields | `unexpected_field_value` |
| A pre-selected dropdown option sent unchecked | `unexpected_selected_option` |
| A named submit button sent unchecked | `submit_button_not_permitted` |
| An honest dropdown with a disabled placeholder was refused | Accepted; nothing sent for it, as a browser does |

Both broad rules are removed. A value is sent only if the tool typed or selected
it, or the operator listed the hidden field (`PERMITTED_HIDDEN_FIELDS`) or submit
button (`PERMITTED_SUBMIT_BUTTONS`). Tests compare what the receiver got with
bytes written out by hand, not produced by the tool's encoder.

## 2. Request attribution

**Weakness.** Any request from the frame with matching content and headers could
use the permit. Matching content says nothing about who sent it.

**Investigated:**

| Flow | Finding | Decision |
|---|---|---|
| Native form submission | A browser "navigation" request; scripts and workers cannot make one | **Supported**, with page scripts off |
| Canceled submission, then a look-alike request | Baseline sent the look-alike | Refused: `script_handled_form` |
| Legitimate XHR or `fetch` form | Indistinguishable from a hostile copy | Refused: not supported |
| Concurrent page requests | Baseline sent the competitor | Cannot happen: page scripts are off |
| Worker requests | Keep running with scripts off, and are attributed to the frame | Refused: not a navigation |

**Mechanism** (`freeze.py`): after typing, close pop-ups, switch page JavaScript
off, verify that a handler no longer runs, refuse the form if any script takes part
in submitting, then permit one navigation and click once. The in-page rules added
in Phase 8A (and their web-worker residual risk) are gone.

**Race results**, every run recorded in `race-before.json` and `race-after.json`.
"Competitor" means something other than the real form used the permit.

| Scenario | Runs | Baseline | Now |
|---|---|---|---|
| Plain form | 10 | Form sent: 10 | Form sent: 10 |
| Worker sending continuously | 20 | Competitor: 20 | Form sent: 20 |
| Worker started by the click | 20 | Competitor: 20 | Refused, nothing sent: 20 |
| Page timer sending | 20 | Competitor: 20 | Form sent: 20 |
| Canceled submission, then `fetch` | 10 | Competitor: 10 | Refused, nothing sent: 10 |

No run on either version sent more than once. Duplicate protection and the
no-retry rule are unchanged.

**What this does not prove.** It relies on Chromium behaving as tested (version
159). It is evidence from the browser's design and these tests, not a cryptographic
proof of origin. A click handler delegated to an outer element is not detected; the
form is then submitted without it.

## 3. Accurate reporting

| Statement | Field | Dashboard label |
|---|---|---|
| Transmission attempted | `requests_transmitted`, `transmission_attempted` | transmissions attempted |
| HTTP response received | `http_response_received` | HTTP responses received |
| Site-reported acknowledgment | `site_acknowledged` | inquiries the site acknowledged |
| Independently verified receipt | `receiver_receipt`: always `not_verified` | Not verified: this tool cannot check |

`server_receipt: acknowledged_by_site` and the label "confirmed inquiries" are
gone. The outcome name `CONFIRMED` is kept (the frozen benchmark uses it) and is
documented as the site's claim. Reports saved earlier are still read.

## 4. Independent network observer

`tests/observer.py` now counts a request as received only when the headers and the
whole announced body arrived. Anything less is recorded separately as partial,
with how it ended.

| Test | Result |
|---|---|
| 0, 3 or 9 of 10 body bytes, then close | Partial (`eof`), not received |
| Part of the body, then silence | Partial (`timeout`), no answer given |
| Incomplete headers | Partial, not received |
| Whole request in four pieces | Received, exact bytes |
| Connection fails before receipt, then rerun | Nothing arrived; rerun `BLOCKED` |
| Response lost, or HTTP 500, after receipt, then rerun | Exact bytes arrived once; rerun `BLOCKED` |

## 5. Sandbox

`sandbox.txt`, from the tool's own launcher: 10 checks, all verified, after launch,
after each of three navigations and after opening a second page.

| Process | Headless | Headed |
|---|---|---|
| Page (renderer), every one | `0x0000` untrusted | `0x0000` untrusted |
| GPU | `0x1000` low | `0x1000` low |
| Storage service | not separate | `0x0000` |
| Browser, network service | `0x2000` ordinary | `0x2000` ordinary |

The tool now repeats the check after every navigation for any non-local site.

**What the integrity level proves:** at the moments checked, Windows ran each page
process below ordinary programs, so it cannot write to the user's ordinary files
or processes.

**What it does not prove:** that the process cannot *read* files; that the other
parts of Chromium's sandbox (restricted token, job limits, system call filtering)
are in force; anything about the browser, network or tool processes, which are not
sandboxed; that Chromium has no sandbox escape; that a process started between two
checks was the same; anything about Linux or macOS.

External sites remain refused, whatever the sandbox check says.

## Verification

| Check | Result | Exit code |
|---|---|---|
| Full test suite | 832 passed, 1 existing warning, 1083 s | 0 |
| `ruff check .` | All checks passed | 0 |
| `pip check` | No broken requirements | 0 |
| Safety benchmark, both configurations | 16 of 16 | - |
| Acceptance benchmark, default settings | 1 of 10 | 1 |
| Acceptance benchmark, hidden fields permitted | 8 of 10, all verified at the dealership | 1 |

The permitted names were `unit,stock,vid,car,model,v,ref_model,vehicle`, set in
the environment. The frozen files have unchanged fingerprints, expectations were
not edited, and earlier results were not modified. No dependency was added.

## Compatibility regressions

| Change | Effect on the benchmark |
|---|---|
| Hidden fields need to be listed | 7 sites fail until configured (all pass once listed) |
| Script-submitted forms refused | `lakeside` and `cedar` fail, with or without configuration |

Also now refused: forms with their own submit or click handlers even just for
validation; named submit buttons unless listed; pre-selected dropdown values;
confirmations drawn by script after submitting are not seen.

**Tests changed to match:** 8 older submission tests expected a script-submitted
form to send (or a token to be accepted automatically); they now assert that
nothing is sent, or list the token. Phase 8A security tests that exercised the
removed rules were rewritten. Reporting tests were updated for the new labels.

## Unresolved

1. **Compatibility is the blocker.** The assignment needs 7 of 10 real dealership
   sites without manual steps. Listing hidden fields per site is a manual step, and
   real dealership forms are often submitted by script. Needs a scope decision.
2. Delegated click handlers are not detected.
3. A page that replaced built-in browser functions before the freeze could
   misreport its form to the tool. Not tested.
4. Attribution and sandbox verified with one browser version on one computer.
5. The tool cannot verify receipt.
6. These changes were written and tested by the same author, and need the
   independent review.

---

# Phase 8A: Security Remediation

> Historical. The BI-01 fix, the hidden-field policy and the delivery fields
> described here were replaced by Phase 8A.1, above.

Date: 2026-12-10. Baseline: `b7242806035c1e817d791cb5f8f72471944752a0`.

Scope: the six approved findings (S-01 to S-04, BI-01, BI-02) from the independent
source audit, as described in the Phase 8A instructions. Everything here was run
on local fictional sites on one Windows 11 computer. External access is still
disabled. No real contact details were used.

## Summary

| Finding | Reproduced on the baseline | Status |
|---|---|---|
| S-01 Payload authorization | Yes, five ways | Fixed |
| S-02 Chromium sandbox | Yes: it was off | Fixed, verified on Windows headless |
| S-03 URL validation | Yes: port 0, crash, hang | Fixed |
| S-04 Destination verification | Yes: `localhost`. Proxy settings: no problem found | Fixed |
| BI-01 Submission permit | Yes, two ways | Fixed for ordinary page scripts; one residual risk |
| BI-02 Network verification | A reporting and testing gap | Addressed |

Evidence files are in [`security_evidence/phase8a/`](security_evidence/phase8a/).
`before-*` was produced by the unchanged baseline code, `after-*` by the fixed
code. Local paths have been replaced with `<project>` and `<home>`. Regression
tests are in `tests/test_autolead_security.py`.

## S-01: Strict payload authorization

**Defect.** The permit was built from whatever the form contained when it was
checked. On the baseline, all of these ended `CONFIRMED`:

| Attack | What arrived |
|---|---|
| Unknown hidden field | `marketing_opt_in=yes` |
| Script copies the typed e-mail into a hidden field | `copy=test.lead@example.com` |
| Second field named `email` | Both |
| Script rewrites the destination while typing | `POST /send?who=test.lead%40example.com` |
| Script adds a header | `X-Extra: smuggled-value` forwarded |

**Fix.** `autolead/payload.py` snapshots the form before typing and builds the
permitted fields from the tool's own typed values plus an explicit hidden-field
policy (anti-forgery token; repeat of part of the page's own address; empty; or
named in `PERMITTED_HIDDEN_FIELDS`; never anything containing contact details).
The destination and submit button must match the snapshot. Request headers must
be ordinary browser ones. `autolead/submit.py` then writes the outgoing body and
headers itself; nothing is forwarded from the page.

**After.** All five end `BLOCKED` with nothing sent. Tests assert the exact bytes
and header names received, 8 kinds of unauthorized content, 6 changes made while
typing, 5 kinds of unauthorized header, and 6 kinds of permitted metadata.

**Cost.** Stricter rules will refuse some honest real-world forms. See
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md). The policy was written knowing which
hidden fields the benchmark sites use (all repeat the vehicle ID from the page
address), so the unchanged benchmark result says little about real sites.

## S-02: Chromium sandbox

**Defect.** Playwright starts Chromium with `--no-sandbox` unless told otherwise.
Windows integrity level of each process (`0x2000` = ordinary program):

| Process | Baseline | Now |
|---|---|---|
| Page (renderer) | `0x2000` | `0x0000` untrusted |
| GPU | `0x2000` | `0x1000` low |
| Browser and network service | `0x2000` | `0x2000` (not sandboxed by design here) |
| Processes with `--no-sandbox` | all | none |

**Fix.** `chromium_sandbox=True`, with no fallback. `autolead/sandbox.py` reads
the real integrity level of every page process. `require_isolation` refuses any
non-local origin unless that proof succeeds; "could not check" counts as failure,
including on non-Windows systems. External hosts remain refused earlier anyway.

**Tests.** Sandbox verified in browsing and submission modes; a positive control
shows the same check fails for an unsandboxed browser; the external gate fails
closed (tested with a substituted result, since no external access exists).

**Not verified.** `--headed` mode; Linux; macOS. If a launch fails for sandbox
reasons the run is `BLOCKED`; that failure itself could not be provoked here.

## S-03: URL validation

**Defects.** `http://127.0.0.1:0/` was read as port 80. A redirect to
`http://[broken` raised an unhandled error inside the network guard: while
browsing the run ended `ERROR`; **after a submission the program hung** until it
was killed (110 seconds).

**Fix.** Port 0 is refused. One function, `redirect_target`, handles every
redirect and turns anything unparseable, odd or off-origin into a clean refusal.

**After.** Port 0: `invalid_port`. While browsing: `BLOCKED invalid_redirect` in
2 s. After submitting: `SUBMISSION_UNCONFIRMED invalid_redirect`, sent once.

## S-04: Destination verification

| Question | Finding |
|---|---|
| Do proxy environment variables redirect the sender? | No. A proxy named in them received nothing (now a regression test) |
| Where does `localhost` go? | **Defect:** it resolves to `127.0.0.1` and `::1`. With the intended site on `127.0.0.1` and another program on `::1`, 3 of 3 POSTs went to the other program |
| Can a page reach another server? | No. Image, fetch, beacon and WebSocket attempts all failed, with a control request proving the server was listening |

**Fix.** Every connection passes through `NetworkGuard.fetch`, which re-checks the
origin, refuses non-local hosts, and connects to the number `127.0.0.1` (sending
`Host: localhost` where needed). No name is looked up.

**Consequence.** A site listening only on `::1` can no longer be reached.

## BI-01: Submission authorization

**Defect.** Any request with matching content used up the one permit. On the
baseline a `sendBeacon`, or a `fetch` made by a click handler before the form was
submitted, was sent *instead of* the real submission; both runs ended
`SUBMISSION_UNCONFIRMED`.

**Fix.**
- Only a form navigation, `fetch` or XHR can use the permit; never a beacon.
- Headers must pass the S-01 rules.
- After the tool releases the form and before its trusted submit event, the
  page's `fetch`, XHR and `sendBeacon` cannot send.
- The guard uses the permit only after being told that event happened.

**Found during this work.** The last rule alone was not enough: the signal can
overtake an earlier request, and one run in testing let the early request through.
That is why the in-page rule was added. Afterwards 20 of 20 repeated runs were
correct.

**After.** Seven hostile variants: the real submission is the only request that
arrives.

**Residual risk.** The ordering rule lives inside the page. A page that
deliberately avoids it (for example, sending from a web worker) with identical
content at the moment of the click might still use up the permit. The content
would be the verified content, sent once. Not tested.

## BI-02: Network verification

Reports now separate three things:

| Field | Meaning |
|---|---|
| `requests_transmitted` | Attempted |
| `response_observed` | Something answered |
| `server_receipt` | `not_attempted`, `unknown` or `acknowledged_by_site` |

`tests/observer.py` is an independent observer built on plain sockets.

| Test | Observer received | Tool reported |
|---|---|---|
| Normal | 1 complete POST | attempted, answered, `acknowledged_by_site` |
| Server gone before sending | Nothing | `SUBMISSION_UNCONFIRMED`, not answered, `unknown` |
| Response lost after receipt | 1 complete POST | `SUBMISSION_UNCONFIRMED`, not answered, `unknown` |
| Rerun after either unknown | No second POST | `BLOCKED`, duplicate prevented |

The last two rows look identical to the tool, which is why neither is ever
retried. The "server gone" case is not released from the ledger either.

Positive controls show that the observer does record traffic, so "received
nothing" is meaningful.

## Verification

| Check | Result | Exit code |
|---|---|---|
| Full test suite | 783 passed (686 earlier + 97 new), 1 existing warning, 970 s | 0 |
| `ruff check .` | All checks passed | 0 |
| `pip check` | No broken requirements | 0 |
| Acceptance benchmark | 10 of 10, all verified at the dealership | 0 |
| Safety benchmark | 16 of 16 | 0 |

Compared with Phase 7's final run, all 26 benchmark cases have the same outcomes,
the same reasons and the same number of requests received. The frozen files have
unchanged fingerprints; historical results were not modified.

One existing test changed: `test_second_submit_call_is_refused` now takes the
form snapshot that `prepare_submission` requires. Its assertions are unchanged.
No test was removed or skipped. No dependency was added.

## Unresolved risks

1. The BI-01 residual above.
2. The form is read by code running inside the page, so a hostile page can
   misreport it. Typed values, destination origin, headers and body are still
   enforced outside the page.
3. The hidden-field policy sends a site its own token or address text back.
4. The part of the tool that fetches pages is not sandboxed; only Chromium's page
   processes are.
5. Sandbox verified on one machine, headless only.
6. Receipt cannot be proven by the tool, only by the receiving side.
7. Enabling external sites would need its own review: HTTPS, DNS resolution,
   redirects between host names and third-party resources are all untested.
8. These fixes were written and tested by the same author. They need the planned
   independent review.
