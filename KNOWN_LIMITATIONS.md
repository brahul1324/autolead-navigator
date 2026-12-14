# Known Limitations

## Current

- A confirmation reference is copied into the report only if it contains a digit or
  is a capitals-and-hyphen code such as `SIM-AFAEADFF`. Other letter-only codes are
  missed. This never changes the outcome.
- **External access is off.** `EXTERNAL_ACCESS_ENABLED = False`. The HTTPS gateway
  is implemented and tested only against local servers with a test certificate
  authority, never against a real website or a real public address.
- External mode loads nothing from other hosts (CDN scripts, styles, widgets) unless
  they are listed form providers. Many real dealership pages depend on such hosts,
  so discovery or forms may fail there.
- A redirect to another host (for example from `dealer.com` to `www.dealer.com`) is
  refused: start at the final address.
- Only port 443 and only host names with a public address. HTTP/2-only or
  HTTP/3-only sites have not been considered.
- Certificates are checked against the request client's own trust list; an extra
  authority named in `NODE_EXTRA_CA_CERTS` is also trusted.
- External reports are JSON and log files only (`<report-dir>/external/`); the
  dashboard and CSV do not include them.
- The sandbox proof exists for Windows only; external runs are refused elsewhere.
- While an external run is in progress, another program on this computer could use
  the gateway, but only to open connections to the approved hosts on port 443.
- **Compatibility mode proves less.** Scripts run, so the tool cannot show that the
  page did not choose the moment of sending (a timer, a worker). What is bounded:
  one request, to the verified address, with exactly the verified fields. Strict
  mode proves who made the request, and remains the default.
- A page's success message is the page's own claim in `--compat`; it is reported as
  `site_acknowledged`, never as receipt.
- The holdout `double-send` case ends `SUBMISSION_UNCONFIRMED`, not `CONFIRMED` as
  its frozen expectation says: the page sends twice and shows success only after
  the second (refused) request. Exactly one inquiry was sent and saved, and the
  tool reported no confirmation it did not see. The expectation was left unchanged
  and the case is reported as failed (5 of 6).
- A vehicle ID under a neutral field name (`v`, `x`, `p`) is accepted in `--compat`
  only when it is exactly the vehicle's own link ID and no other vehicle on the
  page has it. An ID not present in the link is refused.
- Submission has only ever been run against sites on this computer.
- Contact details must be fictional, or exactly the ones approved in the scope file.
- With external access off, it accepts only addresses on this computer.
- It has never been run against a real dealership website.
- The environment has been verified only on one Windows 11 machine.
- No authorized environment for real test submissions has been identified.

## Discovery

Likely to matter on real websites:

- **Strict single origin.** A redirect from `example` to `www.example`, or from
  http to https, is blocked. So are inventory subdomains and all third-party
  scripts, styles and data, which many real sites need in order to work.
- Looks at most one level below an inventory page (for a link saying "new") and
  at most three pages of results. No search filters, "load more" buttons or
  infinite scroll.
- Only follows real links (`<a href>`), not clickable boxes driven by scripts.
- English wording only.
- A listing needs a model year in its text or image description.
- On a page headed as new inventory, a name like "2027 Make Model" is accepted
  without a price. A used vehicle listed there with no used wording at all would
  be taken for new.
- A vehicle page with no price, specification, mileage or inquiry wording of its
  own is rejected, for example one whose only content is an embedded form from
  another company.
- Any "certified" or "used" wording in a listing excludes it, even if unrelated.
- Any CAPTCHA element on a page stops the run, even one on an unrelated form.
- A site with no inventory link takes about 5 seconds to report, due to waiting.
- GET requests within the authorized site are allowed, including its own tracking.
- The unfamiliar test layouts were written by the same author as the rules, so
  they are weak evidence of generalization.

## Forms

- Only `<form>` or `role="form"`. Loose inputs and shadow-DOM forms are missed.
- Custom dropdowns, date pickers and styled controls that hide the real input
  are not handled. Required radio buttons are not supported.
- Multi-step forms are not supported.
- English wording only.
- A single excluded word excludes a form: for example a "Sales and Service"
  contact form is skipped.
- Two similar forms on one page are rejected as ambiguous, even if both would work.
- Pop-ups are opened only by buttons with recognised wording.
- Forms with mandatory consent cannot reach `FORM_READY`.
- Forms in iframes from another address are handled only in `--compat`, only for
  an address named with `--authorize-form` and `--authorize-submit`. Tested only
  with local stand-ins.
- Filling happens offline, so forms that need the server while typing (address
  lookup, live validation) may behave differently. `FORM_READY` does not prove
  that a submission would succeed.

## Submission

**Only plain HTML forms that the browser submits itself are supported.** Many real
dealership forms are likely to be refused. On the local benchmark, 6 of 10 sites
can be submitted with default settings.

Refused, nothing sent:

- **Any form submitted by JavaScript** (AJAX, `fetch`, XHR), however honest, and
  any form with its own submit, click or key handler, including one that only
  validates the input. Two of the ten benchmark sites are like this.
- **Any page with a `click` handler outside the form** (on an outer element, the
  document or the window), even for navigation or analytics, which is common on
  real sites. One benchmark site is like this.
- **Hidden fields that cannot be tied to the selected vehicle**: anti-forgery
  tokens, sources, campaign codes, and vehicle IDs under unrecognised names (one
  benchmark site calls it `v`). They can be listed in `PERMITTED_HIDDEN_FIELDS`,
  which is manual per-site setup.
- A submit button with a name, unless listed in `PERMITTED_SUBMIT_BUTTONS`.
- A dropdown showing a pre-selected value the tool did not choose.
- Pre-filled visible fields, pre-selected radio buttons, the same name twice, and
  fields filled in by script while typing.
- JSON bodies, multipart or file uploads, GET forms and multi-step forms.

Other limits:

- A vehicle identifier is recognised from its name and a matching value. A site
  that used such a field for something else, with the vehicle's own ID in it,
  would have it sent back.
- A model-name identifier needs at least two listed vehicles to compare.
- Delegated handlers for events other than `click` are not detected.
- Scripts are off after submitting too, so a confirmation drawn by JavaScript is
  not seen: `SUBMISSION_UNCONFIRMED`. So is a confirmation shown anywhere other
  than the page that replaced the form.
- Anti-forgery schemes that rely on cookies have not been tested.
- Confirmation is recognised by English wording. Other wording gives
  `SUBMISSION_UNCONFIRMED`. A site that shows a success message although it
  discarded the inquiry would be reported `CONFIRMED`: the tool sees only what the
  site says.
- Mandatory consent cannot be given, so such forms are never submitted.

## Security limits that remain

- Attribution depends on Chromium really stopping page scripts and really not
  letting scripts or workers make navigation requests. Verified by test on
  Chromium 159 only; it is not a cryptographic proof.
- The form is inspected in an isolated world, out of reach of page scripts. The
  earlier steps that find pages, vehicles and forms still run alongside them; they
  choose what to look at, not what may be sent.
- A listed hidden field is trusted: whatever identifier the site put there is sent
  back to that site.
- The sandbox was verified on one Windows 11 computer, headless and headed. Not on
  Linux or macOS. See SECURITY_REMEDIATION.md for what the check does not prove.
- A sandbox reduces what a malicious page can do; it is not a guarantee. The
  program that fetches pages for the browser is not sandboxed.
- An administrator of the computer, or another program already listening on the
  authorized `127.0.0.1` port, is outside what these checks can prevent.
- Receipt cannot be verified by the tool itself, only by the receiving site.

## Duplicate protection

- It covers one copy of the project on one computer. Another computer, or another
  copy of the folder, has its own ledger.
- Deleting `.autolead/ledger.db` erases the history.
- A new `--test-session` name, or a different `TEST_EMAIL`, counts as a new
  inquiry. This is deliberate, and means a person can override the protection.
- A submission the site really did reject stays refused too, because the tool
  cannot tell whether it was saved. Retrying needs that deliberate override.
- It is per dealership, so a second vehicle at the same dealership is refused.
- A run that is killed between reserving and sending leaves the inquiry refused,
  although nothing was sent.
- There is no command to view or edit ledger entries.

## Reports

- Saved only when `--report-dir` is given, and written when the run ends. A run
  that is killed leaves no report.
- Redaction works by known values and patterns. It cannot recognise every kind of
  personal information a website might show, such as a person's name.
- A screenshot shows whatever the vehicle page shows, which on a real site could
  include staff names or phone numbers.
- Runs finishing at the same moment in one folder may leave the CSV and dashboard
  missing one of them until the dashboard is rebuilt. The JSON reports are complete.
- The dashboard is a snapshot, and has not been tried with thousands of reports.
- The dashboard was checked only in Playwright Chromium, not in Firefox or Safari
  or with a screen reader. It has a dark theme only and needs JavaScript.
- The duration chart shows the latest 40 runs.
- Expected outcomes must be written by hand, by execution ID.
- What the command prints on screen is not redacted beyond what it was before.

## Isolation

- This is not a proof of complete network isolation. Specific routes were tested
  (see TEST_RESULTS.md), only with Playwright Chromium 159 on one Windows 11
  machine. There was no packet capture or operating-system firewall check, so
  traffic the browser makes outside these routes would not have been seen.
- WebRTC was tested with one local UDP listener only.
- Pages load online (without any contact data) before the network is cut, and
  pop-up buttons are clicked during that stage.
- In submission mode the browser is locked but not set offline, so protection
  rests on the guard and the dead-end proxy.

## Benchmark

- With default (strict) settings the frozen original benchmark reaches 6 of 10,
  below the 7 of 10 target. With `--compat` it reaches 10 of 10. The compatibility
  rules were designed after the failures were known (lakeside, cedar, granite,
  ironwood), so that score is **not** an independent result.
- The holdout benchmark was written and frozen (commit 57bfd68) before the
  compatibility code existed, but by the same author, and its sites were adjusted
  during writing so that a hand-driven browser could complete them. Two
  discovery rules (a section heading naming used cars; a details page recognised by
  its inquiry form) were added after the first holdout run showed redwood, summitview
  and ember failing. The final 10 of 10 therefore also reflects fixes made after
  seeing failures.

- The sites, the expectations and the tool were all written by the same AI
  assistant. They are not independent evidence in the way another person's
  websites would be.
- The fixes were made after seeing which benchmark sites failed, so the final
  score shows those problems are solved. It does not predict the score on sites
  never seen.
- Every site is far smaller than a real dealership website: no HTTPS, cookie
  banners, third-party scripts, ads or bot protection.
- The `foreign-frame` safety case ends with the expected outcome but one step
  early (the vehicle page is rejected), so it does not exercise the frame check.

## Simulator

- Much simpler than real dealership websites: no cookie banners, ads, pagination,
  search filters, multi-step forms, third-party widgets or cross-origin iframes.
- Vehicle lists are the same three fictional vehicles on every site.
- The CAPTCHA is a labeled placeholder, not a real anti-bot system.
- No CSRF protection or rate limiting.
- It was written by the same author as the planned tool, so passing it risks
  overstating how well the tool generalizes.
- Flask's development server is used; it is for local testing only.
- Leads are held in memory and lost when it stops.

## By design

- CAPTCHA and anti-bot protection will not be bypassed, so protected sites
  cannot be completed automatically.
- Submissions are limited to authorized environments.
- No runtime LLM: page understanding must rely on deterministic rules.
- Forms in cross-origin iframes will not be filled (planned design).

## Anticipated risks (not yet tested)

- Dealership websites differ widely in layout and navigation.
- Inquiry forms may be in iframes, pop-ups or third-party widgets.
- Some sites may not show a clear submission confirmation.
- Success on simulated pages may not carry over to real websites.
