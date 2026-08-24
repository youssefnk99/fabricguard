# Architecture

## Purpose

FabricGuard answers one question: **do DEV, TEST, PROD and Git tell the same
story about the same artifacts?** Everything in the design serves that question,
and two properties are treated as non-negotiable:

- **Determinism.** Two scans of an unchanged tenant produce identical findings,
  an identical score, and byte-identical exports. A verdict that drifts between
  runs is not evidence.
- **Explainability.** Every finding carries the facts that produced it. A
  reviewer must be able to disagree with FabricGuard and see exactly where.

## Data flow

```
                    ┌────────────────────┐
                    │     Connector      │   read-only, metadata + hashes only
                    │  (demo | fabric*)  │
                    └─────────┬──────────┘
                              │  TenantSnapshot  (immutable)
                              ▼
                    ┌────────────────────┐
                    │      Matcher       │   logical id → mapping → name → similarity
                    └─────────┬──────────┘
                              │  ArtifactMatchGroup[]  (+ evidence, + rejections)
                              ▼
                    ┌────────────────────┐
                    │    Rule engine     │   FG-001 … FG-008, group-level
                    └─────────┬──────────┘
                              │  Finding[]  (stable ids, deterministic evidence)
                              ▼
                    ┌────────────────────┐
                    │   Scoring          │   confidence weighting → per-rule caps
                    └─────────┬──────────┘
                              │  ReadinessScore  (+ full breakdown)
                              ▼
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
        ┌──────────┐   ┌────────────┐   ┌──────────┐
        │ Storage  │   │  Exports   │   │ Explainer│   narrative only,
        │ (SQLite) │   │ JSON/CSV/  │   │(offline) │   never feeds back
        └──────────┘   │   HTML     │   └──────────┘
                       └────────────┘
```

`*` The `fabric` and `azure_devops` connectors are documented interface stubs in
this milestone. They make no network call.

## Layer boundaries

| Layer | Package | Depends on | Must never |
|-------|---------|-----------|------------|
| Domain | `domain/` | nothing | import any other layer |
| Connectors | `connectors/` | domain | write, or return content |
| Matching | `matching/` | domain | read the clock or the network |
| Rules | `rules/` | domain, matching | mutate the snapshot, read the clock |
| Scoring | `scoring/` | domain, rules | invent findings |
| Storage | `storage/` | domain | store a secret |
| Exports | `exports/` | domain | embed a non-deterministic value |
| Services | `services/` | all of the above | be imported by a lower layer |
| UI | `ui/`, `app.py` | services | contain business logic |

The dependency arrow points one way. `domain/` knows about nothing else, which
is what lets the rule engine be tested with a hand-built snapshot and no
filesystem, no database and no Streamlit.

## Dependency injection

`ScanService` receives its connector, matcher, rule engine and explainer rather
than constructing them:

```python
ScanService.create(settings, connector=..., rules=...)
```

That is why `tests/test_rules.py` can run a single rule against a three-artifact
snapshot, and why swapping the demo connector for a real one later is a
constructor argument rather than a refactor.

## Determinism: where non-determinism was designed out

| Risk | Mitigation |
|------|-----------|
| Wall clock in age rules | Rules read `snapshot.reference_date`; the fixture carries it. `RuleContext` exposes no other clock. |
| `hash()` randomisation | Ids use `sha256` via `stable_id()`. `PYTHONHASHSEED` is irrelevant. |
| Dict / set iteration order | Every collection is sorted before it leaves a function. |
| Union-find ordering | The root of a set is always its lexicographically smallest member, so the partition never depends on the order unions were requested. |
| Float drift in penalties | Confidence weighting is integer-only: `(base × confidence + 50) // 100`. |
| Timestamps in exports | Exports embed the run's own `completed_at`, never `now()`. |
| Similarity ratios | Rounded to 4 decimals before they enter any output. |

The two wall-clock fields that remain — `started_at` and `completed_at` — record
when a scan happened and are excluded from every equality check. The run **id**
is derived from the content of the verdict, not the clock, so rescanning an
unchanged tenant yields the same id.

## Matching: why it is conservative

Evidence is applied in a fixed priority order:

| Priority | Evidence | Confidence | Merges? |
|----------|----------|-----------|---------|
| 1 | Same logical id + compatible type | 100 | yes |
| 2 | Explicit human source mapping | 95 | yes |
| 3 | Same normalised name + compatible type | 85 | yes |
| 4 | Name similarity above threshold | — | **never** |

Two rules override everything above:

**Similarity never establishes identity.** Crossing the threshold attaches a
candidate to the group, flags `requires_human_confirmation`, and stops. Names
are a hint about intent, not proof of identity.

**A technical-identity conflict always wins.** If two artifacts share a
normalised name but declare different logical ids, the merge is refused and
recorded — even if a human source mapping asks for it. A human can tell us two
things are the same; they cannot make contradictory identity metadata coherent.
That has to be fixed at the source, and FG-006 says so.

Confidence is then reduced by 15 when an environment holds several candidates,
and by 10 when an unconfirmed look-alike is attached. Anything under 90 is
marked as needing human confirmation.

**Match confidence is not risk.** A 70%-confidence match means "we are not sure
these are the same artifact", not "this artifact is 70% healthy". They are
reported in separate columns and never combined into one number.

## Normalisation: what it deliberately does not do

`normalize_name` strips accents, casefolds, and collapses runs of
non-alphanumeric characters to single spaces. It does **not** strip environment
decorations, version suffixes or team prefixes.

Those tokens genuinely distinguish artifacts often enough that deleting them
would silently merge unrelated things — and a wrong merge is far more damaging
than a missed one, because it produces confident drift findings about two
artifacts that were never related. When a team's naming convention differs per
environment, the correct answer is an explicit source mapping in the fixture,
not a cleverer normaliser.

## The AI boundary

```
Findings ──▶ ExplanationRequest ──▶ Provider ──▶ text
   ▲                                              │
   └──────────────── no path back ────────────────┘
```

`ExplanationRequest` carries a score and findings, and returns prose. There is
no field, method or return value by which a provider could add a finding, remove
one, or move the score. A hallucinating model produces a badly worded paragraph
next to evidence that contradicts it — never a wrong Go/No-Go.

In this milestone the only provider is `DeterministicExplainer`, an offline
template engine. `services/ai_explainer.py` imports no HTTP client.

### Adding a remote provider later, safely

1. Implement `ExplanationProvider` in its own module.
2. Send only `ExplanationRequest.to_prompt_payload()`: rule ids, severities,
   counts, environment names. Never a display name, artifact id, or hash.
3. Keep it opt-in and default it off (acceptance criterion A8).
4. Read the credential from the environment at call time. Never persist or log it.
5. Keep `DeterministicExplainer` as the offline fallback.
6. Record `used_external_service=True` on the explanation, so the audit trail can
   answer "did this summary leave the machine?" for any historical run.

## Storage notes

- **Timestamps are ISO-8601 text, not `DateTime`.** SQLite has no native
  timestamp type and the DBAPI adapter drops the timezone. Storing the string
  keeps a run byte-identical across a save/load round-trip.
- **Collections are JSON columns.** Member id lists and evidence maps are read
  back whole and never queried field by field. Anything the UI filters on —
  severity, rule id, status — is a real indexed column.
- **Foreign keys are explicitly enabled.** SQLite ignores `ON DELETE CASCADE`
  unless `PRAGMA foreign_keys=ON` is set per connection. `ScanRepository` sets it
  on every connect; without it, re-saving a run orphans its child rows.
- **Saves are idempotent.** The same tenant rescanned produces the same run id,
  so re-saving is the normal path. The existing row is removed through the ORM
  (so `delete-orphan` cascades run) and flushed before the new insert.

## Out of scope for the MVP

Deliberately excluded, not forgotten:

- Artifact types beyond reports and semantic models (dataflows, pipelines,
  lakehouses, notebooks).
- Any write operation, anywhere.
- Validating whether a DAX measure is *correct*. FabricGuard compares
  fingerprints across environments; it has no opinion on business logic.
- Multi-tenant SaaS, authentication, RBAC.
- Real connectors (a later milestone, read-only, personal test tenant first).

## Next milestone

A read-only Fabric connector exercised against a personal test tenant. Two
prerequisites, in order:

1. Pin the definition-hash canonicalisation (normalised line endings, stable key
   ordering, excluded volatile metadata) so FG-005 compares like with like.
   Until then a mismatch is indistinguishable from a formatting difference.
2. Confirm the least-privilege app registration can enumerate workspaces, and
   decide the behaviour when it cannot: report reduced coverage, never fail open
   and score missing artifacts as absent.
