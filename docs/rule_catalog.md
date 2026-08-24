# Rule catalog

**Catalog version: 1.0.0**

Every finding FabricGuard produces comes from exactly one rule in this document.
Rules are implemented in `src/fabricguard/rules/catalog.py` and each has
dedicated tests in `tests/test_rules.py`.

The catalog version is recorded on every persisted run and in every export, so a
verdict from six months ago can always be re-read against the rules that
produced it.

## Summary

| Rule | Condition | Severity | Penalty per finding | Max penalty |
|------|-----------|----------|--------------------|-------------|
| FG-001 | Artifact missing from an expected environment | Critical | 10 | 25 |
| FG-002 | Report dependency points to a missing semantic model | Critical | 12 | 25 |
| FG-003 | Definition differs between the release candidate and production | High | 8 | 20 |
| FG-004 | Multiple candidates exist for the same match | High | 7 | 20 |
| FG-005 | Workspace definition is out of sync with Git | High | 5 | 15 |
| FG-006 | Technical identity is incompatible | High | 7 | 15 |
| FG-007 | Artifact is orphaned in one environment | Medium | 3 | 10 |
| FG-008 | Deployment history is missing or stale | Low | 1 | 5 |

## How a penalty is calculated

Three steps, in order:

**1. Base penalty.** Each rule declares what one finding costs.

**2. Confidence weighting.** A finding built on an uncertain match costs less,
because part of what it reports may be a matching error rather than a real
problem:

```
penalty = max(1, (base_penalty × match_confidence + 50) ÷ 100)     # integer division
```

The arithmetic is integer-only, so it never produces a floating-point difference
between two runs on two machines. A finding always costs at least 1 point: a
low-confidence match still deserves a reviewer's attention, and a zero-cost
finding would be invisible in the breakdown. Rules with no meaningful match
confidence (FG-006) pass `None` and are not weighted.

**3. Per-rule cap.** The sum of all findings from one rule is capped at that
rule's maximum. Without a cap, a tenant with forty artifacts missing from TEST
would score zero and a tenant with four would also score zero — the number would
stop discriminating between them. Whenever a cap bites, the score breakdown says
so and shows the uncapped total.

## Precedence between overlapping rules

Some conditions are two views of the same underlying problem. Rather than let
both fire and quietly double-charge the score, the narrower rule stands down and
the finding that does fire records what it suppressed in its `suppresses` field.

| Situation | Rule that fires | Rules that stand down |
|-----------|-----------------|----------------------|
| Present in exactly one environment | FG-007 (orphan) | FG-001 |
| Present in 2+ environments, missing from some | FG-001 (missing) | — |
| Incompatible logical ids under one name | FG-006 (identity) | FG-001, FG-007 |

An artifact that exists only in DEV is not "missing from TEST and PROD" in any
useful sense — it was never promoted at all. Reporting it once as an orphan is
both cheaper and more honest than reporting two critical absences.

## Aggregation level

Rules aggregate at the level of a **match group**, not an individual artifact. A
report bound to a missing model in three environments is one broken binding, so
it produces one FG-002 finding listing three environments — not three findings
that would triple the penalty for a single mistake.

## Finding identity

Every finding carries a stable id derived from its business key only:

```
FND-<sha256("<rule_id>|<sorted artifact ids>|<sorted environment ids>")[:12]>
```

The prose is deliberately excluded from the hash. Rewording a `reason` therefore
does not change the identity of a finding, so a reviewer who dismissed one
yesterday still recognises it today. The same property is what lets
`data/demo_expected_findings.json` pin exact finding ids.

---

## FG-001 — Artifact missing from an expected environment

**Severity:** Critical &nbsp;|&nbsp; **Penalty:** 10 per finding, capped at 25

**Condition.** A match group is present in at least two environments but absent
from at least one expected environment. Groups present in exactly one
environment are reported by FG-007; groups in identity conflict by FG-006.

**Evidence recorded.** Artifact type, display name, environments missing,
environments present, the full expected environment list, match confidence.

**Why it matters.** A partial promotion means the environments no longer tell
the same story, and anything downstream that expects this artifact will fail.

**Recommended action.** Confirm whether the artifact was deliberately withheld.
If not, promote it through the deployment pipeline. If it was, record the
exclusion so future scans stay quiet.

---

## FG-002 — Report dependency points to a missing semantic model

**Severity:** Critical &nbsp;|&nbsp; **Penalty:** 12 per finding, capped at 25

**Condition.** A report declares a semantic-model reference that resolves to no
semantic model **in the report's own environment**, by logical id or by
technical id. A model living in another environment does not count: a PROD
report bound to a model that only exists in DEV is exactly the breakage this
rule exists to catch.

**Evidence recorded.** Display name, environments affected, the unresolved
reference, and the resolution scope used.

**Why it matters.** The report cannot refresh or render. This is a broken
deployment, not a cosmetic difference.

**Recommended action.** Deploy the missing model, or repoint the report to the
model that environment actually holds. Verify the binding, then rescan.

---

## FG-003 — Definition differs between the release candidate and production

**Severity:** High &nbsp;|&nbsp; **Penalty:** 8 per finding, capped at 20

**Condition.** For the **last two environments of the configured promotion
order** — TEST and PROD by default — the same match group carries different
definition hashes. Teams that add a UAT stage get `(UAT, PROD)` compared instead,
without a code change.

**Evidence recorded.** Display name, the definition hash in each of the two
environments, and which pair was compared.

**Why it matters.** What was validated in the release candidate is not what is
running in production, so the sign-off does not cover the deployed artifact.

**Recommended action.** Establish which definition is intended. Re-promote if
production has drifted; investigate the direct production change if it has not.

---

## FG-004 — Multiple candidates exist for the same match

**Severity:** High &nbsp;|&nbsp; **Penalty:** 7 per finding, capped at 20

**Condition.** A match group holds more than one member in a single environment,
**or** carries an unconfirmed look-alike proposed by name similarity. Refusals
caused by a hard identity conflict belong to FG-006, not here.

**Evidence recorded.** Display name, match confidence, whether human
confirmation is required, the duplicate members per environment, and any
unconfirmed candidates with their similarity ratio.

**Why it matters.** Every downstream verdict about this artifact rests on a guess
until a human settles which one is which.

**Recommended action.** Confirm which artifact is real. Assign a logical id, or
add an explicit source mapping, so the next scan matches it without guessing.
Retire or rename the duplicate.

---

## FG-005 — Workspace definition is out of sync with Git

**Severity:** High &nbsp;|&nbsp; **Penalty:** 5 per finding, capped at 15

**Condition.** An artifact declares a Git path, and either no committed
definition was captured for it, or the committed hash differs from the deployed
hash.

**Evidence recorded.** Per affected environment: the Git path, the workspace
hash, the committed hash, and the commit id where available.

**Why it matters.** The repository is no longer a reliable record of what is
running, so a redeploy from source would silently change behaviour.

**Recommended action.** Decide which side is authoritative. Commit the workspace
change, or update the workspace from source. Do not release while they disagree.

> **Implementation note for the real connector milestone.** For this rule to be
> meaningful against a live tenant, the committed hash and the deployed hash must
> be computed the same way over the same canonical form — normalised line
> endings, stable key ordering, excluded volatile metadata. Pinning that
> canonicalisation is the first task of that milestone. Until then a mismatch
> would be indistinguishable from a formatting difference and the rule would
> generate noise instead of signal.

---

## FG-006 — Technical identity is incompatible

**Severity:** High &nbsp;|&nbsp; **Penalty:** 7 per finding, capped at 15
&nbsp;|&nbsp; **Not confidence-weighted**

**Condition.** Two artifacts share a normalised name and a type but declare
different logical ids, so the matcher refused to merge them.

**Evidence recorded.** Display name, the conflicting logical ids, environments
affected, each artifact with its environment and logical id, and the explicit
merge decision.

**Why it matters.** The name says these are the same artifact; the identity
metadata says they are not. FabricGuard refuses to guess, so no drift comparison
between them is trustworthy until this is resolved.

**Recommended action.** Decide which logical id is correct and align on it. If
they really are different artifacts, rename one so the collision stops hiding a
genuine comparison.

---

## FG-007 — Artifact is orphaned in one environment

**Severity:** Medium &nbsp;|&nbsp; **Penalty:** 3 per finding, capped at 10

**Condition.** A match group has members in exactly one environment, more than
one environment is expected, and the group is not in identity conflict.

**Evidence recorded.** Display name, artifact type, the only environment it
occupies, the environments it is absent from, and the matching evidence that
came up empty.

**Why it matters.** It is either work in progress, or something abandoned that
is still consuming capacity and confusing inventories.

**Recommended action.** Decide the intent: promote it, mark it as
environment-only, or delete it.

---

## FG-008 — Deployment history is missing or stale

**Severity:** Low &nbsp;|&nbsp; **Penalty:** 1 per finding, capped at 5

**Condition.** An artifact has no recorded deployment timestamp, or its last
deployment is older than the configured threshold (default 180 days) measured
from **the snapshot's reference date, never from the wall clock**. That is what
makes the rule reproducible: a stored run keeps the same verdict forever.

**Evidence recorded.** Display name, environments affected, the threshold in
days, the reference date, and the last deployment date per environment.

**Why it matters.** This breaks nothing on its own, but it means an incident
review cannot establish what changed or when.

**Recommended action.** Confirm the artifact is still in use. If it is, redeploy
it through the pipeline so a dated record exists. If not, retire it.

---

## Adding a rule

1. Subclass `Rule` in `rules/catalog.py`, declaring `rule_id`, `severity`,
   `title`, `condition`, `base_penalty` and `max_penalty` as class variables.
2. Implement `evaluate(context) -> Iterator[Finding]`, using
   `self.build_finding(...)` so the finding gets a stable id and a
   confidence-weighted penalty automatically.
3. Aggregate at match-group level, and declare any `suppresses` relationship.
4. Append it to `ALL_RULES`.
5. Add a test class to `tests/test_rules.py` with at least one positive and one
   negative case, and extend the coverage guard at the bottom of that file.
6. Add a section to this document.
7. Bump `RULE_CATALOG_VERSION` in `src/fabricguard/__init__.py`.

A rule may not call the network, mutate the snapshot, or read the wall clock.
Those three constraints are what make two scans of the same input produce
byte-identical findings.
