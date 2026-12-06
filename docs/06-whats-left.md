# What is left

Written 6 December 2026, standing at the end of milestone 7c-2.

This is the remaining work, in build order, from the next slice to the last
phase. `docs/03-build-plan.md` says what the whole project is; this file says
only what has not been built, in enough detail to start any one of these
without going back and deciding it again.

Done so far: milestones 1 to 6 in full, and 7a, 7b, 7c-1, 7c-2.

---

## Where the line is

| | |
|---|---|
| **Next** | 7c-3 — the result report, send-outs, QC log |
| **Then, in Phase A** | 7d radiology · 7e inventory · 7f pharmacy · 8 billing · 9 demo data and first deploy |
| **Phase B** | 10 wards · 11 money and people · 12 the platform level |
| **Phase C** | 13 telemedicine and portal · 14 interoperability and hardening · 15 launch polish |
| **Phase D** | not started until A–C are live |

The order inside milestone 7 is not negotiable: **7e before 7f**, because
dispensing moves stock and exactly one place may own the quantity.

---

# Milestone 7 — the rest of it

## 7c-3 — the result report, send-outs and the QC log

Three things that each finish a loop 7c-1 and 7c-2 left open.

**The result report as a PDF.** A released report a ward can print and a
patient can be handed. WeasyPrint is already a dependency, the GTK libraries
are installed in CI and in the production image, and `apps/documents` already
renders QR-verifiable PDFs against the public verification page — so this is a
template and a view, not an infrastructure slice.

What the page has to carry:

* The hospital, the branch, the patient's name, hospital number, sex and age
  **as at the sample date**, not as at printing.
* The accession number, who collected, when, and when the laboratory received
  it — a clinician reading a potassium needs to know how long the tube sat.
* Every analyte: value, unit, the reference band **as it was copied onto the
  row**, and the flag. Never the current catalogue band, or an old report
  re-flags itself when a supervisor corrects a range.
* Critical values marked so they survive a monochrome ward printer — a
  symbol and a word, not colour alone.
* Who entered it, who released it, and when. A single-handed release says so
  on the face of the report, in the words already stored in
  `self_verified_reason`.
* Amendments: the version number, and that an earlier version existed. A ward
  holding version 1 on paper must be able to tell that the paper is stale.
* A QR that verifies against the public page, like every other document.
* Not released, not printable. There is no draft PDF.

**Send-outs.** Tests this laboratory does not do, referred to an outside one.
`LabPanel.is_send_out` already exists on the catalogue, so a whole panel can be flagged today. What is missing is the send-out record itself and the worklist lane.

* Mark an analyte or a whole test as sent out, to a named external laboratory,
  with the date sent and the courier or contact — a reference laboratory is a
  phone call, not an API.
* The worklist must show it as a lane of its own. A sent-out test is neither
  on the bench nor finished, and today it would sit in "awaiting results"
  looking like somebody forgot it.
* Bringing the result back in: entered by hand against the same analyte, with
  the external laboratory recorded as the source, and judged against *our*
  bands or theirs — theirs, when they gave one, because their method is not
  our method. Store which.
* A sent-out result still goes through verification, and still fires the
  critical alert. The route in does not change the duty.
* Turnaround: the expected date back, and past-due reporting that counts it,
  because the test nobody chases is the one that was posted to Lagos.

**The quality-control log.** What the bench runs each morning before it runs a
patient.

* Control material per analyte, with a lot number, an expiry and a target mean
  and standard deviation.
* A run records the measured value; the system computes the deviation and
  applies Westgard rules — at minimum 1-3s and 2-2s, which is what catches a
  drifting analyser.
* A failed control blocks result entry for that analyte until somebody records
  what they did about it. That block is the point of the log; a QC log you can
  click past is paperwork.
* The day's QC status visible on the worklist, so a scientist sees it before
  picking up a tube rather than after.

## 7d — radiology

Orders, modality scheduling, reports, private file uploads.

* Modalities (X-ray, ultrasound, CT, MRI) with their own rooms and hours; a
  request becomes a booked slot.
* The radiographer's worklist, mirroring the laboratory's shape — the pipeline
  idea is already proven, reuse it rather than invent a second one.
* Reports with **sign-and-lock and versioned amendments**, the same rule as
  clinical notes and lab reports: after signing, a number or a finding is
  never edited in place.
* Image and document uploads behind signed URLs with the existing 300-second
  TTL. A chest film is as identifying as a name.
* No DICOM viewer here — that is Phase D. This milestone stores and serves
  files, it does not render studies.

## 7e — inventory and the stock ledger

Before pharmacy, because only one place may own the quantity.

* Items with NAFDAC registration numbers, forms, strengths, pack sizes.
* Batches: batch number, expiry, cost, quantity, location.
* Suppliers, purchase orders, goods received notes — a received note is what
  creates stock, nothing else does.
* The **stock ledger**: append-only movements, every one of which names its
  reason and its document. Quantity on hand is derived from the ledger, never
  stored and adjusted, or two screens will disagree and both will be wrong.
* Transfers between branches, stock counts with variance, wastage with a
  reason, valuation.
* Alerts: below reorder level, expiring within ninety days, expired and still
  on a shelf.
* FEFO picking is decided here and used by 7f: first to expire, first out.

## 7f — the live prescription queue and the safety checks

The showpiece, and the moment the whole project was described around: the
doctor signs, and the pharmacist's screen updates with the allergy,
interaction and stock position already resolved.

* The queue as a board: new, being prepared, ready to hand over, blocked. The
  mock in `frontend/staff/src/screens/Pharmacy.tsx` is the agreed shape — it
  runs on `DEMO_PHARMACY` today and must be rewired to the real API.
* Checks before a pharmacist can act: allergy, drug interaction,
  duplicate therapy, dose range by weight and age. An allergy **blocks**; the
  only offered action is to query the prescriber. A pharmacist must never
  dispense past a block by pressing the button they always press.
* Stock and price visible on the line; out of stock says **where** it is in the
  group and how much, because the realistic next action across three branches
  is a transfer, not a refusal.
* Substitution requests back to the prescriber. Partial dispensing. FEFO batch
  picking off the 7e ledger. Dispensing labels as PDFs.
* Counselling notes, refills, the controlled-drug register, OTC point of sale.
* Every dispense writes the stock ledger. Nothing adjusts a quantity directly.

---

# Milestone 8 — billing and cashier

* Price lists per payer, so the same test has a self-pay price, an HMO price
  and a corporate price.
* Automatic charges from orders, dispenses and bed-days. Packages.
* Patient wallet, part payments, Paystack. Refunds. Waivers with approval.
* A4 and thermal receipts, QR-verifiable.
* Cashier shifts: open, take money, close, reconcile. End-of-day report.

# Milestone 9 — demo data and the first deploy

The milestone that makes the project showable, and the one a portfolio is
actually judged on.

* "Lifeline Specialist Hospital", two branches, staff in every role.
* ~500 synthetic patients with Nigerian names, six months of histories,
  visits, results, admissions, stock, bills, corporate clients, HMO claims —
  enough that every report has a believable shape.
* Several sample hospitals at the platform level, in different plans and
  states.
* One-click demo logins for every role, clearly labelled as demo.
* The guided **"follow a patient"** walkthrough: book → triage → consult →
  lab → pharmacy → pay → follow-up.
* Nightly reset of demo tenants only, never a real one.
* Live: Neon, hosting, Upstash, R2. Then verify the live site anonymously at
  three widths, light and dark, console clean.

**End of Phase A: a working hospital system, live, that can be sent to a
client.**

---

# Phase B

# Milestone 10 — wards and specialist units

* Admissions, the **live bed board**, transfers, ward rounds, care plans.
* The **MAR**: due, given, missed — the drug chart, which is the ward's
  equivalent of the prescription queue.
* Observation and fluid charts, diet orders, discharge summary PDF, barcode
  wristbands.
* Maternity: antenatal with risk flags, delivery, postnatal, **Nigeria's
  national immunisation schedule with reminders**, birth notifications.
* Theatre: scheduling, the safety checklist, consent, procedure notes.
* Mortuary and death certification.

# Milestone 11 — the money and people side

* Corporate clients with credit limits and monthly statements.
* HMO / NHIA: enrolees, pre-authorisation codes, capitation versus
  fee-for-service, claim batches and export, rejections and resubmission.
* Accounts: revenue by department, service, doctor and payer; expenses;
  payables; visiting-consultant fee sharing; daily cash report; Excel export.
* HR: profiles, documents, **professional licences with expiry alerts**,
  rosters, attendance, leave.
* Equipment and maintenance. Incidents, complaints, SMS satisfaction surveys.
* Staff chat and the notification centre.
* Reports and analytics, plus the **NHMIS / DHIS2-style monthly export**.

# Milestone 12 — the platform level

* Public marketing site: pricing, FAQs, book a demo.
* **Hospital verification queue** — CAC, state Ministry of Health licence,
  MDCN number, documents; approve, reject or request changes. A hospital
  explores demo data while it waits.
* Plans, feature flags, **Paystack subscriptions**, invoices, failed-payment
  reminders, grace period, then read-only mode. Never deletion without notice
  and an export.
* Platform console: hospitals with status, plan, usage and health; tickets;
  announcements; metrics; platform audit.
* **Time-limited support access grants** — no standing back door.
* Full data export, so a hospital can leave.

---

# Phase C

# Milestone 13 — telemedicine and the patient portal

* Choose a specialty or doctor → availability → pay → **join a secure video
  call in the browser**, with chat and file sharing.
* Async consults: symptom form plus photographs.
* Doctors use the same EMR. E-prescribe to this pharmacy for pickup or
  delivery, or to **any** pharmacy as a QR-verifiable prescription. Order
  labs. Refer to an in-person visit.
* The patient portal PWA: appointments, video consults, results,
  prescriptions, bills, online payment, downloads, family members, refill
  reminders, consents, and NDPA data access, export and deletion requests.
* Phone verification by one-time code.
* `frontend/portal` is three stub files today. This milestone is where it
  becomes an application.

# Milestone 14 — interoperability, help, hardening

* Read-only **FHIR R4** API: Patient, Encounter, Observation, Condition,
  MedicationRequest, DiagnosticReport, AllergyIntolerance. Documented.
* In-app help centre per role, first-login guided tours, keyboard shortcut
  reference.
* Security hardening pass: headers, rate limits, dependency audit, a written
  threat model.
* Accessibility pass: WCAG AA, screen reader, keyboard-only.
* Performance pass: query budgets, N+1 hunt, indexes, Lighthouse.

# Milestone 15 — launch polish

* Load test: concurrent WebSocket clients on the journey board, bulk import,
  report generation.
* README with screenshots per role at phone, tablet and desktop, light and
  dark; architecture diagram; permissions matrix; the patient-journey story;
  engineering decisions.
* Final deploy and anonymous verification.
* A plain-English list of what has to be done by hand: accounts, keys, domain,
  DNS.

---

# Phase D — planned, built on request

Not started until A–C are live. Listed because the architecture leaves room
for it: AI clinical scribe · AI helpers (symptom triage with red flags,
no-show prediction, stock forecasting, long-history summaries) · React Native
apps with push · offline-first mode · lab analyser integration (HL7 v2 / ASTM)
and a DICOM/PACS viewer · Yoruba, Hausa, Igbo and Pidgin · a partner pharmacy
network · integrations (NIN, NHIA e-claims, WhatsApp and USSD booking, BP and
glucose devices, public API and webhooks, white-label domains) · ambulance and
home care with live map tracking.

Three of these constrain decisions **now** and must keep being honoured in
every milestone above:

* **Offline-first** → every write endpoint takes a client-generated
  idempotency key, so a replayed queue cannot double-charge or
  double-dispense.
* **i18n** → every user-facing string goes through i18next from the first
  component.
* **White-label** → tenant resolution supports a subdomain source, and all
  branding reads from `Organisation.settings`.

---

# Debts to clear along the way

Found while building 7b and 7c, not yet fixed. None blocks the next slice;
all of them will cost more the longer they sit.

1. **No alert bell in the staff top bar.** `apps/alerts` has shipped and
   raises critical-result and amendment alerts, but the staff chrome has no
   entry point for them — only the theme buttons and the avatar. The alerts
   reach the doctor by their route, and then have nowhere to be seen. Smallest
   honest home for this is milestone 7d, alongside the second producer of
   alerts.
2. **`frontend/staff/src/screens/Pharmacy.tsx` and parts of `FrontDesk.tsx`
   still run on `DEMO_*` static data** from the visual-direction milestone.
   FrontDesk is the worse of the two, because it is a screen a user would
   believe. Pharmacy is rewired in 7f; FrontDesk should be rewired sooner.
3. ~~**`docs/01-data-model.md` describes laboratory models that were never
   built.**~~ **Cleared 6 December 2026:** §7 of that document now maps every
   designed entity to what was built, including `Result`, `ResultVersion`,
   verification on `LabRequest` and the general `alerts` app. Keep it current:
   every new module adds its row there.
4. **Date-dependent tests.** `next_weekday()` in `tests/test_reminders.py`
   failed every Monday and passed the other six days, undetected for a
   fortnight. The same shape of bug can hide anywhere a test builds a date
   from "today". Worth one sweep for `localdate()` and `now()` in test
   scaffolding, and a frozen-clock run of the full suite across a week.

## Found in the full read-through, 6 December 2026

These are promises the design documents make that the code does not keep yet. The first four are commitments the docs call *from day one* or *required*. They are listed here so they are scheduled, not discovered.

5. **Two-factor authentication is challenged but not required.**
   - What works: sign-in asks for a code from anyone who has enrolled an authenticator.
   - What is missing: there is no screen to enrol one, and a member of staff without one gets a full session. The API comment says the front end enforces it; the front end only shows a warning banner.
   - The README, `SECURITY.md` and `02-tenancy-and-permissions.md` all say "mandatory".
   - **Fix:** build the enrolment screen (QR, confirm a code, recovery codes). Then make the API refuse everything except enrolment to a member of staff without an authenticator, with a test.
   - **When:** before milestone 9, because a live demo cannot contradict the README.
6. **No idempotency keys on write endpoints.**
   - `03-build-plan.md` says every write endpoint takes a client-generated key "from day one", so an offline queue cannot double-charge or double-dispense. None does yet.
   - It is cheapest to add before 7f (dispensing) and 8 (payments), where a replay costs drugs or money.
   - **Fix:** one middleware or base-view mixin, honoured by every POST/PATCH, plus a test that replays a request.
7. **No string goes through i18next.**
   - The packages are installed in both frontends, but no component uses them. `03-build-plan.md` calls retrofitting this "weeks of work", and every new screen adds to the bill.
   - **Fix:** set up the provider and an `en` resource file. Convert the shell and one screen as the pattern, then convert each screen as it is next touched, and make it a rule for new screens.
8. **Sensitive fields are not encrypted at rest** (`01-data-model.md` §5).
   - The permission gate and the audited reads work. The `EncryptedTextField` envelope layer does not exist, so a stolen backup would expose a note marked sensitive.
   - This was meant to arrive with the laboratory, where HIV results land. It is needed before any HIV test is put in the catalogue for a real hospital, and at the latest at milestone 9.
9. **Frontend tests are almost absent.**
   - There is one vitest file. No Playwright, no axe, no load test, against the testing strategy in `03-build-plan.md`.
   - **Fix:** the Playwright "follow a patient" run belongs with milestone 9's walkthrough. Add vitest coverage for the lab worklist's state logic sooner, because it is the most complex screen (1,400 lines).
10. **`render.yaml` and `fly.toml` do not exist**, although `00-decisions.md` and the README say they were written at milestone 2. `infra/` holds the Dockerfile, a Procfile and the compose file. Write them at milestone 9. (The README was corrected on 6 December 2026.)
11. ~~**The root `README.md` still said "milestone 2 of 15".**~~ **Status banner, roadmap ticks and docs table updated 6 December 2026.** Still to do: the screenshots per role at milestone 9, once there is a live demo to point at. The README's "mandatory two-factor" wording becomes true only when item 5 is done.
12. **No screen for the audit log.**
    - The hash-chained log is built, verified and is the strongest security story in the project, but `/audit` shows "not built", planned for milestone 12.
    - A read-only, filterable list for the auditor and medical-director roles is a small slice. It would let the demo *show* that views are logged rather than only say so. Worth pulling forward into milestone 9.
