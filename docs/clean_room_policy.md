# Clean-room, privacy and synthetic-data policy

This document states the rules this repository is built under. They are not
aspirational: several of them are enforced by tests, and the rest constrain what
code is allowed to exist here at all.

## 1. Intellectual property

FabricGuard is built **from scratch**, from its own written specification and
from public documentation only.

The following are prohibited in this repository, without exception:

- code, scripts, notebooks, queries or configuration owned by any employer;
- documents, screenshots, diagrams or specifications owned by any employer;
- internal project names, workspace names, report names, dataset names, server
  names, file paths, URLs, tenant ids, workspace ids or user names;
- business rules, thresholds, naming conventions or governance policies derived
  from an employer's internal practice rather than from public sources;
- any real data of any kind, from any organization.

Everything in `data/` is invented. The organization "Northstar Analytics", its
environments, workspaces, reports, semantic models, identifiers, hashes, commits
and timestamps are all fictional and were authored for this project.

`tests/test_demo_contract.py::TestFixtureShape::test_no_real_organization_appears`
fails the build if a named real employer appears in the fixture. That test is a
backstop for a mistake, not a substitute for the rule.

### Development conditions

Development is performed on personal hardware, on personal accounts, outside
working hours, using only:

- the public Microsoft Learn documentation for Fabric, Power BI, Git integration
  and deployment pipelines;
- public REST API reference documentation;
- open-source libraries listed in `pyproject.toml`.

## 2. Read-only by construction

No layer of this product performs a write, publish, delete, commit, deploy,
refresh or update operation against Fabric, Power BI or Git. This is enforced
structurally rather than by policy:

- `connectors/base.py` defines the connector contract. It exposes exactly one
  operation, `collect()`, which returns a snapshot. There is no method on the
  protocol that could carry a write.
- `connectors/fabric_connector.py` and `connectors/azure_devops_connector.py`
  are documented interface stubs. They import no HTTP client, make no network
  call, and raise `ConnectorNotAvailableError` from `collect()`.
- `tests/test_demo_contract.py::TestDemoModeHasNoWriteCapableConnector` asserts
  that neither connector class exposes a method named `create`, `update`,
  `delete`, `publish`, `commit`, `deploy` or `push`.

When the real connectors are eventually implemented, they will issue `GET`
requests only. That constraint is recorded in each stub's module docstring so it
survives into the implementation milestone.

## 3. Metadata only, never content

Connectors return identifiers, names, timestamps and **content hashes**. They
never return, store or transmit:

- report layouts or visual definitions;
- DAX measures, calculated columns or table expressions;
- Power Query / M source code;
- query results, row data, or any business value of any kind.

FabricGuard compares fingerprints. It can tell you that TEST and PROD hold
different definitions of a model; it cannot tell you what the difference is, and
by design it never learns. This is what allows the tool to be pointed at a
customer's tenant without becoming a copy of their intellectual property.

## 4. Secrets

- No secret, token, password, connection string, tenant id or API key appears in
  source code, tests, fixtures, logs, exports, documentation or prompts.
- `.env` is git-ignored. `.env.example` is committed and contains no real value.
- The SQLite schema in `storage/models.py` has **no column** capable of holding a
  credential. This is deliberate: a schema that cannot store a secret cannot leak
  one.
- Future connectors will receive short-lived tokens as call parameters from the
  host application, and will never persist, log or export them.

## 5. The AI boundary

In this milestone the only explanation provider is `DeterministicExplainer`: an
offline template engine. It reads findings the rule engine already produced and
writes prose about them.

- No external AI provider is contacted. Not OpenAI, not Anthropic, not Azure
  OpenAI, not a local model server.
- No API key is read.
- `services/ai_explainer.py` imports no HTTP client. The guarantee is structural.

**An explainer can never influence a verdict.** Look at `ExplanationRequest`:
it receives findings and a score, and returns text. There is no route by which a
provider could add a finding, remove one, or move the score by a single point.
If a future language model hallucinates, the result is a badly worded paragraph
sitting next to evidence that contradicts it — not a wrong Go/No-Go.

Should a remote provider ever be added, it must send only what
`ExplanationRequest.to_prompt_payload()` returns: rule ids, severities, counts
and environment names. Never a display name, never an artifact id, never a
definition hash, never anything from the customer's business. See
`docs/architecture.md` for the full procedure.

## 6. Privacy

- No personal data is collected, stored or processed. The domain model has no
  concept of a user, an owner, an email address or a login.
- No telemetry, analytics or usage reporting of any kind is present.
- The application runs entirely locally. In demo mode it opens no network
  connection at all.

## 7. Commercial prerequisite

Before any commercialisation, written confirmation of conflict-of-interest rules
must be obtained from the relevant employer. Nothing in this repository
anticipates or presumes the outcome of that review.
