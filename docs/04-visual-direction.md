# Milestone 3 — visual direction

This is a sign-off point. Six screens are built as real working pages so the
look, the density and the behaviour can be argued with **before** the other
forty are built on top of them.

## Where to look

| Screen | URL | What it is for |
|---|---|---|
| Marketing home | `http://localhost:8010/` | The public page that sells Curavia |
| Front desk | `http://localhost:5173/` | The busiest screen in the hospital |
| Doctor consultation | `http://localhost:5173/consultation` | The screen the system is judged on |
| Pharmacy queue | `http://localhost:5173/pharmacy` | The handover, proved |
| Patient journey board | `http://localhost:5173/journey` | Where everybody is, right now |
| Group dashboard | `http://localhost:5173/group` | The owner's view across branches |

Run both servers:

```bash
cd backend && .venv/Scripts/python.exe manage.py runserver 8010
```

```bash
npm run dev:staff
```

The light/dark control is in the top bar of the staff app: light, dark, or
follow the operating system. The marketing site follows the operating system.

## The data is synthetic

Every patient, name, record number and amount in these screens comes from
`frontend/shared/src/demo/hospital.ts`. Nothing is real, and the file says so
at the top.

The clinical models — Patient, Encounter, Prescription, LabOrder — arrive at
milestones 4 to 7. Milestone 3 had to come first, because the point of a
sign-off is to happen before the work it governs. The fixture shapes are the
shapes the serialisers will return, so wiring these screens to the API later
replaces an import and nothing else.

The fixtures include the awkward cases on purpose, because a design that only
handles the happy path is not a design:

- a patient whose allergy history has never been taken, which is not the same
  as a patient with no allergies
- a prescription that collides with a recorded allergy
- a drug that is out of stock here and in stock at another branch
- a wait that has passed the hour
- a name long enough to break a narrow column
- self-pay, HMO, NHIA and corporate patients in the same queue

## The decisions

### 1. Clinical status never depends on colour alone

Roughly one Nigerian man in twenty cannot separate red from green. A triage
board that encodes urgency in hue alone is a safety problem, not a styling
preference.

So every status carries a word as well as a colour — "Red · Immediate", not a
red dot — and `StatusDot` takes a required `label` prop, so the component
cannot be used without one. On the journey board, progress is shown three ways
at once: a filled marker, a position in the row, and the written stage name.

The colour tokens themselves were chosen to stay separable under deuteranopia
and protanopia: critical is held far round towards red, stable sits at a
green-cyan rather than a pure green, and the middle bands differ in lightness
as well as hue.

### 2. The patient banner never moves

`PatientBanner` is pinned to the top of every screen about one patient, and it
always carries the same six things in the same order:

> name · MRN · age and sex · allergies · payer · encounter

Wrong-patient errors are the most common serious error in hospital software,
and they happen when the identifier moves between screens. Allergies sit
immediately beside the name, before anything administrative, and are never
truncated. "No known allergies" is stated explicitly, because a blank space is
ambiguous between *none* and *nobody has asked yet* — and those mean very
different things to a doctor about to prescribe.

### 3. Conflicts are attached to the thing, not thrown as a dialog

On the consultation screen the allergy warning is on the order line from the
moment the drug is added, with the reason written out in full, and the sign
button says what is blocking it and is red rather than a dimmed primary.

An alert that appears after the decision and can be dismissed by reflex *will*
be dismissed by reflex. Alert fatigue is how electronic prescribing systems
end up less safe than paper.

### 4. Touch targets are sized for a gloved finger on a ward tablet

`--size-touch` is 2.75rem and is the floor for anything tappable, including the
smallest button variant. The tablet is the width most of this system will
actually be used at, not the desktop.

### 5. Dark mode is a choice with three states, not two

Light, dark, and follow the operating system — with the OS as the default.
Wards run dim at night and screens are often the brightest object in the room,
so the dark surfaces are warm navy rather than black and text is held below
pure white to stop small type blooming.

Tailwind 4's stock `dark:` variant is media-query only, which a toggle cannot
override, and its documented class strategy ignores the OS. The custom variant
in `tokens.css` answers to both.

### 6. One token file, three applications

`frontend/shared/src/ui/tokens.css` is the single source of colour, radius and
type for the staff app and the patient portal.

The marketing site is hand-written CSS that **mirrors the same values**, rather
than running Tailwind. That is a decision, not a shortcut: the marketing site
is four Django templates, and putting Tailwind there would mean a second build
step and a generated stylesheet that either gets committed and silently drifts
or has to be produced inside the Docker image before `collectstatic` runs. It
is about a dozen numbers; if one changes, change both.

### 7. No photographs of patients anywhere in the staff UI

`Avatar` renders initials only. A face on a queue board is a patient
identifier visible to everyone walking past the screen.

### 8. The owner's dashboard shows no patient names at all

Counts, money, bed occupancy and alerts — nothing that identifies a person,
not even in a tooltip. The permission matrix enforces this separately; the
screen simply has nothing to leak.

## What was deliberately not here at milestone 3

- **Login, MFA and the account screens.** They existed in the API and were tested, and got their designed screens at milestone 4 with the real session. *Since then:* sign-in, sign-up, email verification, accepting an invitation and the MFA code step are all built. **Enrolling an authenticator is not built yet** (see below).
- **The patient portal.** It shares the token file and the primitives. It is built at **milestone 13**, not 11 as first written here.
- **Offline behaviour and the printed documents** (receipts, result slips, prescriptions). *Since then:* consent forms, sick notes and fitness certificates are QR-verifiable PDFs (6e), and so are 50 × 25 mm lab labels (7b). Result reports come in 7c-3, receipts in 8. Offline mode is Phase D.

## Where every screen stands — 6 December 2026

The look agreed here held. Everything below uses the same token file, `frontend/shared/src/ui/tokens.css`:
- teal brand (`oklch … 180`), warm-navy dark mode, colour-blind-safe status colours that always carry a word;
- the fixed `PatientBanner`;
- the 2.75 rem touch floor;
- a three-state theme control;
- a monospace face for numbers.

The shell is a sidebar on desktop and a bottom tab bar on a phone. Menu items appear only when the role has the permission (`needs:` in `AppShell.tsx`). Routes a role can be sent to that do not exist yet show an honest "not built yet" page (`screens/planned.ts`): radiology, inventory, billing, accounts and the audit log.

| Screen | Route | Data | Built in |
|---|---|---|---|
| Marketing home | `:8010/` | Django template | 3 |
| Sign in, sign up, verify email, accept invitation | `/sign-in` … | real | 4 |
| Setup wizard (profile, branches, departments, wards, services, payers, staff) | `/setup` | real | 4b |
| Staff and roles, Import data | `/staff`, `/import` | real | 4c, 4d |
| Group dashboard | `/group` | real | 4e |
| **Front desk** | `/` | **mixed.** Search and registration are real; **the waiting list and balances are `DEMO_WAITING`** | 3, 5a |
| Register patient, patient record | `/register-patient`, `/patients/$patientId` | real | 5a, 5b |
| Appointments, Reminders | `/appointments`, `/reminders` | real | 5c, 5e |
| Journey board, waiting-room TV | `/journey`, `/display/$token` | real, live over WebSockets | 5d |
| Triage | `/triage` | real | 6a |
| Consultation | `/consultation` | real: notes, diagnoses, orders, referrals, consent | 6b–6e |
| Ward | `/ward` | real: task list and handover | 6f |
| Lab catalogue | `/lab-catalogue` | real | 7a |
| Lab worklist | `/laboratory` | real and live: collect, receive, enter, check, release, amend | 7b–7c-2 |
| **Pharmacy** | `/pharmacy` | **all `DEMO_PHARMACY`**: the milestone 3 mock, rewired in 7f | 3 |
| Patient portal | `:5174` | stub of three files | 13 |

**Things a visitor will notice that are not finished:**
1. A warning banner for any member of staff without two-factor authentication, because the enrolment screen is not built.
2. **No alert bell in the top bar**, although critical-result alerts are raised.
3. Front desk and Pharmacy show demo patients that do not match the real records on the other screens.

All three are in the debts list in `06-whats-left.md`.

## What I need from you

Look at the six screens at a phone, tablet and desktop width, in light and
dark, and tell me:

1. Is the density right? A Nigerian hospital front desk is busier than most
   software assumes, and I have erred towards fitting more on screen.
2. Is the teal right as the brand colour, against the status reds and greens?
3. Does the consultation screen look like something a consultant would use
   rather than fight?

Changing these now costs an afternoon. Changing them after forty screens
costs a fortnight.
