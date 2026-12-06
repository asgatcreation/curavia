# Build plan

> **Status, 6 December 2026:** milestones 1–6 are done, and so are 7a, 7b, 7c-1, 7c-2 and 7c-3a. Next is **7c-3b**.
> This file says what the whole project is. [`06-whats-left.md`](06-whats-left.md) has the detail of every remaining slice and the debts found along the way.
> The layout below is the target. Apps that exist today: `core`, `accounts`, `platformadmin`, `patients`, `scheduling`, `journey`, `clinical`, `nursing`, `orders`, `documents`, `catalogue`, `onboarding`, `laboratory`, `alerts`, `marketing`. Some ended up with different names from the plan; `01-data-model.md` §7 maps them.

Each milestone is a **vertical slice that works end to end** — you can click through it in a browser when it is done. Every milestone ends with: tests green, CI green, checked at phone / tablet / desktop widths, checked in dark mode, browser console clean, committed and pushed. I will not tell you a milestone is done without doing those checks.

---

## Repository layout

A monorepo, one git repo, branch `main`.

```
curavia/
├── backend/
│   ├── config/                  settings (base/dev/prod), asgi, urls, celery
│   ├── apps/
│   │   ├── core/                tenancy, base models, audit, permission engine, money, search
│   │   ├── accounts/            users, memberships, roles, MFA, invitations, sessions
│   │   ├── platformadmin/       plans, subscriptions, verification, tickets, support grants
│   │   ├── patients/            records, identifiers, duplicates, merge, consents
│   │   ├── scheduling/          appointments, queues, journey board, display screen
│   │   ├── clinical/            encounters, triage, notes, diagnoses, orders, referrals
│   │   ├── lab/  radiology/  pharmacy/  inventory/
│   │   ├── inpatient/  maternity/  theatre/
│   │   ├── billing/  payers/  accounting/
│   │   ├── hr/  ops/  messaging/
│   │   ├── telemedicine/  portal/
│   │   ├── reporting/  fhir/
│   │   ├── marketing/           public site (Django templates)
│   │   └── demo/                synthetic seed + nightly reset
│   ├── integrations/            sms/ email/ payments/ video/ storage/  ← adapters, one interface each
│   └── tests/                   unit, permissions matrix, tenant isolation
├── frontend/
│   ├── staff/                   React + Vite SPA
│   ├── portal/                  React + Vite PWA
│   └── shared/                  UI kit, API client, types generated from OpenAPI
├── infra/                       Dockerfile, Procfile, docker-compose.yml today; render.yaml and fly.toml at milestone 9
├── docs/                        these documents, ADRs, permissions-matrix.yml, diagrams
├── .github/workflows/ci.yml
├── .env.example                 empty placeholders only
├── LICENSE                      All rights reserved (CarHub style)
├── SECURITY.md
└── README.md
```

Every integration is an **adapter with one interface** (`SmsProvider`, `EmailProvider`, `PaymentProvider`, `VideoProvider`, `FileStorage`). Termii with a Twilio fallback, Brevo, Paystack, LiveKit, R2 — each swappable in one file, each with a fake implementation used by the tests so no test ever touches a real provider.

Frontend types are **generated** from the backend's OpenAPI schema (`drf-spectacular` → `openapi-typescript`), and CI fails if they are out of date. The front end therefore cannot drift from the API.

---

# Phase A — the core hospital (first live version)

### Milestone 1 — Design and sign-off ✓ done
`00-decisions.md`, `01-data-model.md`, `02-tenancy-and-permissions.md`, this file.
**Deliverable: your approval.** No code.

### Milestone 2 — Foundations ✓ done
The skeleton, built to be safe from the first commit.

- Monorepo scaffold, Docker + compose (Postgres + Redis locally), `.env.example`, Neon connection
- Django 6.1 + DRF + Channels + Celery wired and running; health-check endpoint; Sentry
- `core`: `TenantScoped` base, the tenant contextvar and middleware (HTTP + WebSocket + Celery), **Postgres RLS**, money-as-kobo helpers, UUIDv7 keys
- `accounts`: email login, django-allauth, **MFA**, memberships, the 17 role templates, invitations, session/device list
- The **audit log** with hash chaining and a `verify_audit_chain` management command
- The **permission engine**: plan gating, role codes, `django-rules` predicates, field masking
- `docs/permissions-matrix.yml` + the generated test suite + the **tenant-isolation attack suite**
- CI: ruff, mypy, pytest, eslint, typecheck, build — with a badge
- `LICENSE` (All rights reserved), `SECURITY.md`, first README
- **First commit and push to `main`** (you create the empty repo; I add the remote)

**Done when:** CI is green, the permissions matrix and isolation tests pass, and `docker compose up` gives a running app with a login screen.

### Milestone 3 — Visual direction ✓ done *(signed off)*
Before I build 40 screens, I show you six, built as real working pages with real components:

marketing home · front desk · doctor consultation · pharmacy queue · patient journey board · group dashboard

Light and dark, at phone / tablet / desktop. The design language: calm premium clinical software — a patient banner always visible (name, age, sex, MRN, **allergies in red**, alerts), colour-blind-safe status colours, big touch targets for nurses on tablets, keyboard shortcuts for heavy users, WCAG AA. **I stop and wait for your reaction here.**

### Milestone 4 — Onboarding and the hospital shell ✓ done
Owner sign-up → email verification → **setup wizard** ("4 of 7") creating organisation, branches, departments, clinics, wards/beds, service prices, HMO tariffs — from editable templates (common departments, lab catalogue, essential drugs list, price list). Hospital size modes and module switches. Staff invitations and acceptance. **Role-based landing** — every role lands on its own dashboard. Branch switcher. **Excel/CSV import** with column mapping, preview and an error report. Group dashboard with live branch cards and drill-down.

### Milestone 5 — Patients, appointments and the live journey ✓ done
Registration (front desk and self-service) with **duplicate detection and merge**. MRN, patient card with QR, lifetime timeline. Emergency quick-registration. Trigram search. Booking (portal + front desk), doctor schedules and leave, walk-ins, token numbers, the **TV "now serving" screen**, SMS/email reminders, no-show tracking. The **live journey board over WebSockets** — this is the showpiece: every patient, every stage, every wait time, updating as it happens.

### Milestone 6 — Triage, consultation and orders ✓ done
Vitals with BMI and **NEWS2 scoring with alerts**, nursing notes, nurse task lists, shift handover. SOAP notes with specialty templates (including dental chart, eye exam, physiotherapy), ICD coding, problem list, **sign and lock with versioned amendments**, e-signature and stamp. Orders of every type. Internal and external referrals. On-screen consent forms. Autosave drafts. Medical reports, sick notes, fitness certificates as QR-verifiable PDFs.

### Milestone 7 — Lab, radiology, pharmacy, stores ← **you are here**
Lab: live orders, barcode sample labels, reference ranges by age and sex, abnormal and **critical flags with immediate alerts to the ordering doctor**, supervisor verification, send-outs, QC log, PDF results. Radiology: orders, scheduling, reports, private file uploads. Pharmacy: the **live prescription queue** with allergy, interaction, duplicate-therapy and dose checks, stock and price visible, substitution requests, partial dispensing, FEFO batch picking, labels, counselling notes, refills, controlled-drug register, OTC POS. Inventory: NAFDAC numbers, batches, expiry, suppliers, purchase orders, goods received, transfers, counts, wastage, valuation, alerts — all on the **stock ledger**.

**This milestone contains the moment you described:** the doctor prescribes and the pharmacist's screen updates instantly, allergies and interactions and stock already checked.

Built in six slices, each working end to end before the next one starts:

* **7a — the lab test catalogue and reference ranges** ✓ done. What a test is made of, and what normal means for whom. Bands by sex and by age in days, critical thresholds both ways, and the two rules that make flagging unambiguous: no two bands for one sex may overlap, and a band for the patient's own sex beats a general one. Ships a starting catalogue for the thirteen laboratory tests the setup wizard already creates, which the hospital's own supervisor can then correct.
* **7b — the lab worklist, samples and barcode labels** ✓ done. A signed order appears on the laboratory's screen by itself. The collection list is per patient, not per test, and says how many tubes to draw: tests that share a specimen share a tube, so a full blood count and a PCV are one purple top, not two. Accession numbers (`L26-000147`) are allocated under a lock when the blood is drawn — never before, because a label printed early is a label on the wrong tube. Labels are Code 128 plus a small QR, rendered as a PDF at exactly 50 × 25 mm so a barcode is never scaled by a browser into one that will not scan. Rejection takes a reason from a fixed list, puts the tests back on the collection list with a count so the next nurse knows it is a second attempt, and flags a wrong-patient tube as a safety event rather than a redraw. Receiving is the laboratory's own permission, separate from collecting, so a ward cannot close its own loop. The board reads as one pipeline — to collect, on the way, at the laboratory — where a tube is in exactly one place at a time, while "past due" spans every open test including the ones still in a corridor. Lab staff land on it when they sign in.
* **7c-1 — results, flagging and the critical alert** ✓ done. A value per analyte, judged once against the band that fits *this* patient, with the band copied onto the row so a later catalogue correction cannot re-flag a report somebody has already acted on. A critical value addresses the ordering doctor by name before any supervisor has checked it — which is how a laboratory actually works, and the alert says so — once, never twice, enforced by a partial unique index rather than by a check the next caller can forget. A half-entered panel stays on the bench: the request only moves on when every active analyte has a value. Ships the `alerts` app, which is general because the critical result is the first of these and not the last.
* **7c-2 — verification, release and amendment as versions** ✓ done. Releasing a report is a different act by a different person from entering it, and one person may not do both: blocked by default, overridable only where nobody else at that branch holds the verify permission, and the override recorded on the report itself rather than buried in a log. A supervisor forty kilometres away is not a second pair of eyes; a group manager who can open any branch is. Releasing finishes the doctor's order, and a report with a gap in it is not released at all. After release a number is never edited — an amendment copies the superseded value, its band and its reason into an append-only version table, and always tells the ordering doctor, whatever the new value is, because they may have prescribed against the old one. The worklist grows a "to check" lane, because a typed-up report is waiting on somebody who is not standing at a bench.
* **7c-3a — the result report** ✓ done. The released report as A4 a ward can print and a patient can carry to a second hospital. It is a real `Document`, not a PDF conjured on demand, which is what gives it a reference, a QR code, a public page that confirms it without showing a single result, and a way to be withdrawn. An amendment revokes the old document and issues another, so somebody holding version 1 on paper can scan it and be told the copy in their hand has been superseded — the only route there is to a person holding paper. Every band printed is the one copied onto the result row when the value was judged, every age is the age at the sample, and abnormal survives a monochrome printer: a flag letter in its own column and, for a critical value, the word spelled out. There is no draft PDF; an unreleased request answers 409. A blank laboratory report cannot be hand-drafted by a clinician, and every copy printed is counted and audited.
* **7c-3b — send-outs.** Referred tests sent to an outside laboratory, their own lane on the worklist, results brought back in and judged against whichever bands apply, still verified and still alerting, with the turnaround chased.
* **7c-3c — the QC log.** Control material with lot, expiry and a target mean and SD; Westgard 1-3s and 2-2s; a failed control blocks entry on that analyser until it is resolved, and the worklist says so.
* **7d — radiology.** Orders, modality scheduling, reports with sign-and-lock, private file uploads behind signed URLs.
* **7e — inventory and the stock ledger.** Before pharmacy dispensing, because dispensing moves stock and only one place may own the quantity.
* **7f — the live prescription queue and the safety checks.** The showpiece.

Server-rendered PDFs arrive with this milestone: WeasyPrint is now a dependency, and the GTK libraries it needs are installed in CI and in the production image.

### Milestone 8 — Billing and cashier
Price lists per payer, automatic charges from orders / dispenses / bed-days, packages, patient wallet and part payments, Paystack, A4 and thermal receipts, refunds, waivers with approval, cashier shifts and end-of-day reconciliation. All PDFs QR-verifiable against a public verification page.

### Milestone 9 — Demo data and first deploy
"Lifeline Specialist Hospital", 2 branches, staff in every role, **~500 synthetic patients with Nigerian names** and realistic histories, visits, results, admissions, stock, bills, corporate clients and HMO claims across 6 months, so every report has real shape. Several sample hospitals at the platform level in different plans and states. **One-click demo logins for every role**, clearly labelled. The guided **"follow a patient"** walkthrough: book → triage → consult → lab → pharmacy → pay → follow-up. Nightly reset of demo tenants only. Then: Neon + hosting + Upstash + R2 live, and **I verify the live site anonymously** at three widths, light and dark, console clean.

**End of Phase A: a working hospital system, live, that you can send to a client.**

---

# Phase B — the full hospital and the SaaS business

### Milestone 10 — Wards and specialist units
Admissions, **live bed board**, transfers, ward rounds, care plans, the **MAR** (due / given / missed), observation and fluid charts, diet orders, discharge summary PDF, barcode wristbands. Maternity: antenatal with risk flags, delivery, postnatal, **Nigeria's national immunisation schedule with reminders**, birth notifications. Theatre: scheduling, safety checklist, consent, procedure notes. Mortuary and death certification.

### Milestone 11 — The money and people side
Corporate clients with credit limits and monthly statements. HMO/NHIA: enrolees, pre-authorisation codes, capitation vs fee-for-service, claim batches and export, rejections and resubmission. Accounts: revenue by department / service / doctor / payer, expenses, payables, visiting-consultant fee sharing, daily cash report, Excel exports. HR: profiles, documents, **professional licences with expiry alerts**, rosters, attendance, leave. Equipment and maintenance. Incidents, complaints, SMS satisfaction surveys. Staff chat and the notification centre. Reports and analytics, plus the **NHMIS / DHIS2-style monthly export**.

### Milestone 12 — The platform level (your business)
Public marketing site with pricing and FAQs and book-a-demo. **Hospital verification queue** (CAC, state MoH licence, MDCN number, documents — approve / reject / request changes), with demo-data exploration while waiting. Plans, feature flags, **Paystack subscriptions**, invoices, failed-payment reminders, grace period, then read-only mode — never deletion without notice and an export. Platform console: hospitals with status / plan / usage / health, tickets, announcements, metrics, platform audit. **Time-limited support access grants.** Full data export so a hospital can leave.

---

# Phase C — the online clinic and polish

### Milestone 13 — Telemedicine and the patient portal
Choose a specialty or doctor → availability → pay → **join a secure video call in the browser** with chat and file sharing. Async consults (symptom form + photos). Doctors use the same EMR; e-prescribe to the pharmacy for pickup or delivery, or to **any** pharmacy via a QR-verifiable prescription; order labs; refer to an in-person visit. The patient portal PWA: appointments, video consults, results, prescriptions, bills, online payment, downloads, family members, refill reminders, consents, and NDPA data access / export / deletion requests. Phone verification by one-time code.

### Milestone 14 — Interoperability, help, hardening
Read-only **FHIR R4** API (Patient, Encounter, Observation, Condition, MedicationRequest, DiagnosticReport, AllergyIntolerance), documented. In-app help centre per role, first-login guided tours, keyboard shortcut reference. Security hardening pass (headers, rate limits, dependency audit, a written threat model), accessibility pass (WCAG AA, screen reader, keyboard-only), performance pass (query budgets, N+1 hunt, indexes, Lighthouse).

### Milestone 15 — Launch polish
Load test (concurrent WebSocket clients on the journey board, bulk import, report generation). README with screenshots per role at phone / tablet / desktop in light and dark, architecture diagram, permissions matrix, the patient-journey story, engineering decisions. Final deploy and anonymous verification. Then a plain-English list of **what you need to do yourself**: accounts, keys, domain, DNS.

---

# Phase D — advanced (planned now, built when you say go)

Not started until A–C are live. Listed so the architecture leaves room for them:

AI clinical scribe (Claude API; nothing saved without the doctor's signature, patient consent, clearly labelled) · AI helpers (symptom-checker triage with red flags, no-show prediction, stock demand forecasting, long-history summaries) · React Native apps for patients and doctors with push · **offline-first mode** for poor-network clinics · lab analyser integration (HL7 v2 / ASTM) and a DICOM/PACS viewer · Yoruba, Hausa, Igbo and Pidgin in the portal and SMS · a partner pharmacy network with delivery tracking · integrations (NIN verification, NHIA e-claims, WhatsApp booking bot, USSD booking, BP/glucose devices, public API and webhooks, white-label domains) · ambulance requests and home care with live map tracking.

Three of these shape decisions I am making **now**, so they stay possible later:

- **Offline-first** → every write endpoint takes a client-generated idempotency key from day one, so a replayed queue cannot double-charge or double-dispense.
- **i18n** → every user-facing string goes through i18next from the first component. Retrofitting this is weeks of work.
- **White-label** → tenant resolution already supports a subdomain source, and all branding reads from `Organisation.settings`.

---

## Testing strategy

| Kind | Tool | What it covers |
|---|---|---|
| Unit | pytest-django + factory_boy | business rules: NEWS2 scoring, kobo arithmetic, FEFO batch picking, interaction rules, stock ledger balances |
| **Permissions matrix** | generated from `permissions-matrix.yml` | every role × every action × every relationship, against the real API |
| **Tenant isolation** | a dedicated attack suite | deliberate cross-tenant and cross-branch attempts, over HTTP, WebSocket and Celery |
| API contract | drf-spectacular schema snapshot | the OpenAPI schema cannot change silently |
| Frontend unit | vitest | components, forms, zod schemas |
| **End to end** | Playwright | the full patient journey; the doctor-prescribes-to-pharmacist-sees-it live hand-off; cashier payment; an admission |
| Accessibility | axe in Playwright | WCAG AA on the main screens |
| Load | locust or k6 | concurrent journey-board WebSocket clients |

CI on every push: ruff, mypy, eslint, tsc, pytest, vitest, Playwright, frontend build. A badge in the README.

**As built (6 December 2026):**
- **Backend — strong.** Unit, permissions-matrix, tenant-isolation and schema tests: 901 test functions.
- **CI runs five jobs:** `backend-lint`, `cross-tenant-guard`, `backend-tests`, `frontend` (eslint, tsc, build) and `docker`.
- **Frontend — thin.** There is one vitest file (`staff/src/status.test.ts`).
- **Not started:** no Playwright, no axe and no load test yet.

The Playwright patient-journey run is the gap that matters most. It belongs with milestone 9, when the "follow a patient" walkthrough exists to drive it. See the debts in `06-whats-left.md`.

---

## What I need from you, and when

| When | What | Status |
|---|---|---|
| Milestone 1 | The four answers in `00-decisions.md` §5 (name, hosting, marketing-site change, scope priorities) | ✓ done |
| Milestone 2 | An empty **public** repo named `curavia` | ✓ done (`asgatcreation/curavia`) |
| Milestone 2 | A **Neon** account and connection string | Not needed until milestone 9. Local development runs on the Docker containers, and `devserver.py` pins it to them. |
| Before 7d | **Cloudflare R2** (private file storage) | open. Radiology is the first slice that stores uploads. |
| Optional, any time | **Brevo** (email) and **Termii** (SMS) keys | open. Reminders queue and send nothing until they are set; the screen says so. |
| Before milestone 8 | **Paystack test** keys | open |
| Before milestone 9 | **Render**, **UptimeRobot**, **Upstash**, **Sentry**, plus **Neon** and the two database roles for RLS | open |
| Before milestone 13 | A **LiveKit Cloud** account | open |

Click-by-click setup for each one is in `05-accounts-and-keys.md`.

For every one of these I will tell you exactly what to click and what to paste where. **I will never create an account, and I will never see or print your keys.**
