# FabricGuard

**Read-only release intelligence for Power BI / Microsoft Fabric.**

FabricGuard compares the artifacts in DEV, TEST, PROD and Git, matches them with
explainable evidence, applies a deterministic rule catalog, and produces an
auditable release-readiness verdict.

> Know in minutes whether DEV, TEST, PROD and Git tell the same story — before a
> release fails.

---

## Status: clean-room MVP 0.1, fully synthetic

This milestone is a **local, offline demonstration against invented data**. It is
not connected to any Microsoft tenant.

- No network call is made. The demo runs on a machine with no connectivity.
- No Microsoft account, tenant, credential or API key is required or read.
- No write, publish, delete, commit, deploy or refresh operation exists anywhere
  in the codebase. The connector contract has no method that could carry one.
- All data in `data/` is fictional. See [`docs/clean_room_policy.md`](docs/clean_room_policy.md).

The `fabric` and `azure_devops` connectors exist as documented interface stubs
that raise on use. They import no HTTP client.

## What it does

| Capability | Included |
|-----------|----------|
| Synthetic demo tenant (35 artifacts, 3 environments) | Yes |
| Artifact inventory: reports and semantic models | Yes |
| Explainable cross-environment matching with confidence + evidence | Yes |
| Drift detection: 8 rules, FG-001 … FG-008 | Yes |
| Release-readiness score 0–100 with full breakdown | Yes |
| Local scan history (SQLite) | Yes |
| Audit export: JSON, CSV, printable HTML | Yes |
| Narrative explanation | Offline, deterministic, optional |
| Real Fabric / Azure DevOps connection | **Later milestone** |
| Automatic deployment | **Permanently out of scope** |

## What it is not

- Not a validator of whether your DAX or your numbers are *correct*. It compares
  fingerprints across environments; it has no opinion on business logic.
- Not a chatbot bolted onto Power BI.
- Not a tool that changes anything in your tenant. It reports; a human decides.

---

## Installation

Requires **Python 3.12+**.

```bash
python -m venv .venv
```

Activate it — Windows (PowerShell):

```bash
.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
source .venv/bin/activate
```

Install the project with its development tools:

```bash
pip install -e ".[dev]"
```

## Run the demo

```bash
streamlit run app.py
```

Then open <http://localhost:8501>, go to **Configuration**, and press
**Run scan**. No configuration file is needed: every setting has a documented
default and the app runs on a clean machine as-is.

Optionally, copy `.env.example` to `.env` to override defaults. `.env` is
git-ignored and contains no secret — there is no authenticated code path in this
milestone to give one to.

## Run the quality gates

All four must pass:

```bash
pytest
```

```bash
ruff check .
```

```bash
ruff format --check .
```

```bash
mypy src
```

## Reset the local database

Scan history lives in `var/fabricguard.db`, which is git-ignored. Either use
**Configuration → Reset local scan history** in the app, or delete the file:

```bash
rm -f var/fabricguard.db
```

It is recreated automatically on the next scan. The demo fixture is untouched
either way.

---

## The demo scenario

The fixture invents an organization called **Northstar Analytics** with 35
artifacts across DEV, TEST and PROD. It is built so every rule fires at least
once, alongside healthy artifacts that must stay silent:

| # | Scenario | Expected |
|---|----------|----------|
| 1 | Report + model identical in all three environments | *no finding* |
| 2 | Report + model matched by name only, no logical id | *no finding* |
| 3 | `Regional Sales Pipeline Report` missing from TEST | FG-001 |
| 4 | `Partner Commission Report` missing from PROD | FG-001 |
| 5 | `Executive KPI Report` bound to a model that exists nowhere | FG-002 |
| 6 | `Quarterly Tax Provision Model` differs between TEST and PROD | FG-003 |
| 7 | `Customer Churn Report` duplicated in DEV, different technical ids | FG-004 |
| 8 | `Inventory Turnover Model` committed hash ≠ deployed hash in PROD | FG-005 |
| 9 | `Supply Chain Risk Report` under two incompatible logical ids | FG-006 |
| 10 | `Regional Marketing Sandbox Report` exists only in DEV | FG-007 |
| 11 | `Budget Variance Model` last deployed in Jan 2025 | FG-008 |

The expected result is pinned in `data/demo_expected_findings.json` and asserted
by `tests/test_demo_contract.py`:

**9 findings — 3 critical, 4 high, 1 medium, 1 low — score 39/100, Not ready.**

Because a critical finding is a No-Go on its own, the verdict would be
*Not ready* even if the numeric score were 95.

## Screens

1. **Configuration** — demo mode, environment order, scan options, history, reset.
2. **Overview** — score, status, counts by severity, environment coverage.
3. **Artifact Explorer** — searchable match groups and raw artifacts, with the
   evidence and rejected candidates behind every match.
4. **Finding Detail** — evidence, ids, hashes, environments, recommended action.
5. **Release Readiness** — blockers, penalty breakdown, Go/No-Go reasoning.
6. **Audit Export** — JSON, CSV and self-contained printable HTML.

## How the score works

Start at 100 and subtract. Three safeguards keep the number meaningful:

- **Confidence weighting.** A finding built on a 70%-confidence match costs less
  than one built on a certain match, because part of what it reports may be a
  matching error. Integer arithmetic only, so no float drift between machines.
- **Per-rule caps.** No rule may remove more than its declared maximum. Without
  a cap, 40 artifacts missing from TEST and 4 artifacts missing from TEST would
  both score zero, and the number would stop discriminating.
- **Criticals block regardless.** A single critical finding forces *Not ready*
  even at 99/100. The score measures accumulated risk; a critical finding is a
  fact about a broken deployment.

| Band | Verdict |
|------|---------|
| 90–100, no critical | Ready |
| 70–89, no critical | Review required |
| 0–69, or any critical | Not ready |

Full definitions: [`docs/rule_catalog.md`](docs/rule_catalog.md).

## Design guarantees

- **Deterministic.** Two scans of an unchanged tenant produce identical findings,
  an identical score, and byte-identical exports. No unseeded randomness, no
  wall-clock reads inside rules, no `hash()`-order dependence.
- **Explainable.** Every finding carries the facts that produced it and names any
  rule it suppressed, so overlapping problems are charged once and visibly.
- **Conservative matching.** Name similarity proposes candidates; it never merges
  them. Contradictory identity metadata always refuses a merge.
- **Metadata only.** Definitions are compared by hash. Report layouts, DAX and M
  queries never enter the tool, so they can never leak out of it.

## Documentation

| Document | Contents |
|----------|----------|
| [`docs/architecture.md`](docs/architecture.md) | Layer boundaries, data flow, determinism design, AI boundary |
| [`docs/rule_catalog.md`](docs/rule_catalog.md) | Every rule, its evidence, penalty and precedence |
| [`docs/clean_room_policy.md`](docs/clean_room_policy.md) | IP, privacy and synthetic-data rules |

## Explicitly excluded from this MVP

- Any connection to a real Microsoft tenant or Azure DevOps organization.
- Any write operation of any kind.
- Artifact types beyond reports and semantic models.
- Any call to an external AI provider.
- Multi-tenant SaaS, authentication, RBAC.

## Next milestone

A read-only Fabric connector, exercised first in a personal test tenant. Two
prerequisites, in order: pin the definition-hash canonicalisation so FG-005
compares like with like, and settle least-privilege enumeration behaviour so
missing permissions report reduced coverage rather than scoring artifacts as
absent. See [`docs/architecture.md`](docs/architecture.md).

---

Owner: Youssef Nkizi · MVP 0.1 · clean-room · rule catalog v1.0.0
