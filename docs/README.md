# Curavia — design documents

**Curavia** · *cura* (care) + *via* (way) — "the way of care". Repo `curavia`.
The project was first called ClinicOS, and the local folder still has that name, but everything inside it is Curavia. `00-decisions.md` §1 explains the change.

A hospital and clinic operating system sold as SaaS to Nigerian private hospitals, clinics, specialist centres and hospital groups, with an online clinic and a patient portal.

## Where it stands — 6 December 2026

**Milestones 1–6 are done in full, and so are 7a, 7b, 7c-1 and 7c-2.** The next slice is **7c-3**: the result report PDF, send-outs and the QC log.

| | |
|---|---|
| Backend | 15 Django apps, about 35,000 lines and 901 test functions; CI green at `053656c` |
| Staff app | 18 screens, plus the setup wizard and the sign-in flow. Pharmacy runs entirely on demo data and Front desk partly; the rest use the real API |
| Patient portal | a stub of three files |
| Deployed | not yet; that is milestone 9 |

These documents were written before the code. They still state the intent. Where the build went a different way, each document now says so. The remaining work and the known debts are in `06-whats-left.md`.

## Read in this order

| | Document | What is in it |
|---|---|---|
| 1 | [00-decisions.md](00-decisions.md) | **The four settled decisions** (name, hosting, marketing site, scope); the name check with every rejected option and why; the confirmed stack and versions; the Render free-tier numbers; the video-provider comparison. |
| 2 | [01-data-model.md](01-data-model.md) | The five ideas the system rests on, then every entity module by module. Ends with **what was actually built**. |
| 3 | [02-tenancy-and-permissions.md](02-tenancy-and-permissions.md) | How hospitals are kept apart (four layers); how the 18 hospital roles get exactly the right access; break-the-glass; the hash-chained audit log. |
| 4 | [03-build-plan.md](03-build-plan.md) | Repository layout, 15 milestones across Phases A–D, the testing strategy, and which accounts are needed when. |
| 5 | [04-visual-direction.md](04-visual-direction.md) | The design language agreed at milestone 3, and where every screen stands today. |
| 6 | [05-accounts-and-keys.md](05-accounts-and-keys.md) | Every outside account and key: what it costs, when it is needed, and click-by-click setup. |
| 7 | [06-whats-left.md](06-whats-left.md) | **The remaining work in build order**, and the debts to clear along the way. |

Also in this folder:

- [permissions-matrix.yml](permissions-matrix.yml): who can do what. The permission tests are generated from it.
- [cross-tenant-allowlist.txt](cross-tenant-allowlist.txt): the only files allowed to bypass the tenant scope, each with its reason. CI enforces the list.
- [adr/](adr/): architecture decision records.

---

Designed and built by Akanji Oluwaseun Gabriel ([@asgatcreation](https://github.com/asgatcreation)).
