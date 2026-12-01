# Backend Testing Operations

## Guide document runtime

Guide uploads preserve original files in ArtifactStore. Bounded PDF/OOXML and
UTF-8 Markdown format admission runs locally. Trusted ART grants and bounded
read/search tools expose verified text through an isolated fixed parser, including
PDF parsing with `pypdf`; Markdown is read as text, never executed or rendered.
Current inference creates no provider workspace or file allocation. Use the
[Developer Setup](engineering/developer-setup.md) guide for the supported backend
and parser environment. Scripted runtime tests prove contracts; parser isolation
and real storage require their integration proofs. Live model qualification is a
separate explicit probe with credentials, not a prerequisite for document parsing.

Workstream's application tests run against a new local Postgres database per
invocation. Provisioning and cleanup use the admin database; the application
phase receives only a strict `workstream_test_<12 lowercase hex>` database and an ephemeral login without elevated authority.

## Local PostgreSQL diagnostic

Use PostgreSQL 16, matching Backend CI, for reset-schema fingerprint checks.
Catalog identity rendering can differ across major versions even when the
schema is equivalent. A changed fingerprint requires comparing the actual
schema objects on the CI engine; never bypass the check or accept an additional
hash merely to make a different local engine pass.

This focused sequential command checks PostgreSQL provisioning and cleanup. It
is not complete full-suite proof because it does not start or bind a MinIO
provider. Use the hosted semantic-lane workflow below for authoritative
PostgreSQL, MinIO, exact-node, timing, API, and coverage custody.

Keep the admin URL in the environment with `postgresql+asyncpg` and a loopback host.
Never put real or shared credentials in arguments, logs, evidence, or configuration.

```bash
cd backend
tmp_dir=$(mktemp -d)
trap 'rm -rf "$tmp_dir"' EXIT
export WORKSTREAM_TEST_ADMIN_DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@localhost:5433/postgres'
.venv/bin/python -m pytest -q tests/test_isolated_database_runner.py
.venv/bin/python scripts/run_isolated_tests.py --metadata-json "$tmp_dir/database.json" -- .venv/bin/python -m pytest -q --ignore=tests/test_isolated_database_runner.py
unset WORKSTREAM_TEST_ADMIN_DATABASE_URL
```

Run both phases for this sequential local diagnostic. Hosted CI instead
uses 16 independent matrix jobs, one per semantic lane, with a 25-minute lane
limit and a separate fail-closed fan-in job.

The runner removes the admin URL before child launch, overwrites both child database URLs,
removes the nonlocal override, redacts complete URLs, and writes only credential-free metadata.
It attempts to drop the owned database and ephemeral login after success,
failure, timeout, or interruption. Host termination or a database error can
prevent cleanup; recover manually with the database provisioning credential, targeting only the exact strict database and role names reported by local catalog inspection.

## Diagnostic coverage, not a quality quota

All coverage collection uses `backend/pyproject.toml` with
`concurrency = ["thread", "greenlet"]`. SQLAlchemy async operations switch
greenlets within a thread; default thread-only tracing can assign executed
lines to the wrong source file. Do not override that setting in local or
hosted coverage commands. The coverage-contract suite checks actual line
attribution across SQLAlchemy async switches using the repository configuration.
This setting changes measurement, not test selection or exclusions.

Backend and MCP coverage percentages do not gate merges. Backend combines the
16 lane artifacts once for diagnostics, without subsystem/per-file quotas or
focused reruns to raise a number. Artifact integrity and complete test execution
remain blocking. The old floor-computation CLI and unused quota-policy helpers
are removed; their module retains the shared lexical test-safety owner.

Before adding a test, identify the behavior and failure it detects and inspect
existing proof. Before deleting one, name its surviving behavior owner or explain
why its requirement is retired. Preserve authorization, data isolation, lineage,
rollback, concurrency, retry and real storage/database proof. Real API drills
complement these tests; they do not replace controlled failure-path tests.

## Focused checks

The external checker Rust gate runs `cargo test --workspace --locked --
--test-threads=1` from `external_checkers/`. Its kernel file-limit test forks the
test process. Running independent tests concurrently can leave their transient
writable fixture descriptors in that child, causing executable-file-busy errors.
Serial harness execution keeps all workspace tests selected; tests that exercise
concurrency still create and join their own threads. Keep failure propagation
and those internal concurrency checks intact.

The API-guard tests are statically DB-free:

```bash
.venv/bin/python -m pytest -q tests/test_api_contract_e2e.py
```

Runner lifecycle tests require the same admin environment variable:

```bash
.venv/bin/python -m pytest -q tests/test_isolated_database_runner.py
```

Run the destructive API drill only against `workstream_test`, `test_workstream`, or a runner-derived local name:

```bash
WORKSTREAM_DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@localhost:5433/workstream_test' .venv/bin/python scripts/api_contract_e2e.py
```

Do not use `WORKSTREAM_ALLOW_NONLOCAL_E2E_DATABASE` for ordinary proof.

The public task portion of this drill ends at project-authorized claim, which immediately starts work.
It checks that revoked grants deny work and explicitly issues fresh authority
before continuing. The self-activated eligibility endpoint and JSON-packet
submission POST are removed. A passing drill does not certify hidden
admission-backed Submission creation, finalization or post-submit routing.
Those owners require their own bounded integration evidence.

Checker, finalization and review persistence tests may use the explicit stored
Submission fixture in `backend/tests/submission_fixtures.py`. It seeds retained
packet prerequisites and runs the existing finalization/enqueue owners; it is
not a public API or ART-admission success simulation. Tests of new Submission
creation must use the real admission-backed command, not this fixture.

If provisioning fails, confirm the local PostgreSQL provisioning credential can create/drop databases and roles, terminate owned sessions, and reach the named admin database. Diagnostics omit credentials.

## Hosted component selection and complete backend proof

The required GitHub check remains `Backend / test`. Every push to `main` and
every cross-cutting or uncertain PR runs complete proof: sixteen matrix jobs each own a
digest-pinned PostgreSQL service container, a pinned-source MinIO image, and
exactly one dependency lane. A step-level curl health loop admits MinIO before
collection. This is semantic fan-out, not arbitrary test-count sharding: lane
ownership remains repository-defined and exact.

Draft and ready PRs use the same conservative component rules. Backend changes,
including backend tests, run the complete suite. CI controls, unknown paths,
unavailable Git history and external-checker changes also require full execution.
CLI-only and MCP-only changes require their respective public-contract workflows;
mixed client changes require both. Documentation omits runtime checks only for
`README.md`, `CHANGELOG.md`, and Markdown files under `docs/` or
`.commitrail/changes/`; Agent Gates still runs. Other Markdown paths, including
`AGENTS.md` and `CONTRIBUTING.md`, require full execution. Any backend or unknown
path in a mixed change restores complete proof.

Import-only backend test selection was rejected: source readers and injected
ports can cross import boundaries, and shared fixtures can carry state into
tests without executing the originating code again. There is no partial-backend
receipt or alternate evidence validator. These component omissions reduce
unrelated client/documentation work, not the cost of every backend PR.

Draft fan-in publishes `draft-test`, not required `test`. Marking ready starts
the required check even on an unchanged commit; an older green draft result
cannot satisfy it.
Base-branch edits also start a fresh run bound to the new base. On a PR from a
branch in this repository, a title or description edit starts a separate run
that neither cancels nor repeats proof. Its final job is skipped under a distinct
non-required dynamic identity. GitHub currently displays the unevaluated name
expression for this path; if evaluated, it selects `metadata-only`. Neither
`test` nor `draft-test` is emitted by the metadata run. The original
proof-producing run alone owns `test` (or `draft-test` for a draft).
Missing, pending or failed proof stays missing, pending or failed: a metadata
edit never mirrors or replaces its outcome. Fork PR edits continue to run fresh
proof, as do source changes and readiness changes.

The explicit inventory lives in `backend/scripts/test_lane_catalogue.py`.
Authorization preflight runs alongside all sixteen lanes when backend proof is
required. The internal `full-suite` aggregate validates all sixteen lanes and
requires preflight and supporting contracts before validating evidence and coverage;
failed, cancelled or skipped required prerequisites remain blocking. Both final
check names require every selected component to succeed and unselected
components to be skipped. MCP has one reusable workflow called by Backend,
whose result participates in this required fan-in. This
saves serial waiting on valid changes at the cost of lane work when preflight
fails.
Assertion-map validation analyzes each exact historical revision/module once per
invocation, then checks every referenced node and assertion against that analysis.
It does not cache current source or reuse analysis across validation calls.

Non-schema lane jobs use private, 2 GiB RAM-backed PostgreSQL data directories
to reduce ephemeral reset I/O. A runtime guard verifies the mount, capacity,
data directory and enabled `fsync`, `full_page_writes` and `synchronous_commit`
before tests. Real SQL, transaction, lock, isolation, and full hosted behavior
checks remain.
Ordinary storage tests use the existing transactional data reset with canonical
schema verification before and after each test. Tests that own persistent schema
replacement use `postgres_schema_contract` to rebuild it. The contribution
storage function-replacement and trigger-removal controls explicitly roll back
their transaction-local DDL and retain canonical teardown verification. No
assertions or storage tests are omitted.
All three schema-contract shards and the aggregate job retain disk-backed databases.
This is not a production configuration or proof of host-power-loss durability:
[Docker tmpfs data disappears when the container stops](https://docs.docker.com/engine/storage/tmpfs/).
An exhausted mount fails the job; it does not silently change storage or skip tests.

The seven `project_lifecycle_a` through `project_lifecycle_g` lanes
partition PROJECT nodes, checker execution, materialization, evaluation capacity,
output custody and routing AUTH preparation beside initial dispatch/delivery.
All use the existing exact-node hash within the project family. Measured module
overrides in `PROJECT_MODULE_LANE_OVERRIDES` spread expensive proofs across
specific project lanes. Five project lanes repeatedly crossed the 1200-second
deadline on `main` as hosted runner speed varied, so the family grew to seven
lanes and the overrides were re-placed from measured hosted durations. The
[lane capacity record](../.commitrail/changes/ci-lane-capacity.md) records the
measurements; the change alters neither semantic ownership nor test membership.
The lane logs retain all setup/call/teardown phase durations,
including phases below five milliseconds, for performance diagnosis. This output
is bounded by the selected test inventory and remains diagnostic only: it cannot
select tests or override completeness, cleanup or the execution deadline.
Failed setup/call/teardown reports also flush the exact node and phase with a
redacted traceback capped at 65,536 characters before pytest's final summary.
The isolated runner retains those bytes if a later test times out; its existing
outer output buffering and redaction remain in place.
Measure final-report overhead alongside test execution when comparing allocations.
The five `task_lifecycle_a` through `task_lifecycle_e` lanes use the same
deterministic partition mechanism for the remaining TASK and checker nodes.
The three `schema_contracts_a`, `schema_contracts_b`, and `schema_contracts_c` lanes
partition baseline/PostgreSQL schema, reset and isolated-runner contracts, together
with database-backed migration, storage and custody proofs, using that same
exact-node hash. Admin runner tests retain their separate execution kind and
credential custody within each shard; ordinary tests remain isolated. The
nine `shared_foundations_a` through `shared_foundations_i` lanes deterministically
partition exact node IDs from the remaining authorization, artifact, API, and
infrastructure modules. This includes the database-independent repository inspections
in `test_artifact_architecture.py`, `architecture/test_module_boundaries.py`, and
`architecture/test_test_structure_boundary.py`, together with the static authorization
boundary, identifier inventory and record-ID collection checks; schema, reset and
isolated-runner contracts stay in that schema family. Every collected test node, including each Alembic and
shared-foundation node, belongs to exactly one lane.
An explicit per-module owner tuple may order its eligible lanes for measured
distribution. The manifest builder rejects missing, duplicate, or foreign lane
membership before using that order for the exact-node hash.
PostgreSQL schema-contract markers are reserved for tests that own persistent
schema replacement. Transaction-local DDL that explicitly rolls back uses the
ordinary isolated fixture, whose teardown verifies the canonical schema and
rebuilds plus fails if a mutation escapes.

Each affected Backend job binds its checkout to `GITHUB_SHA`, installs pinned
`uv 0.10.7`, verifies the manifest with `uv lock --check`, recreates the backend environment with
`uv sync --frozen` with exactly one project-agent SDK extra plus `dev`, and runs subsequent Python, Ruff, pytest,
docstring and coverage commands through `uv run --frozen`. Its download cache is
keyed by `backend/uv.lock` and the workflow, but the environment itself is never
restored from cache. This makes hosted proof use the exact selected backend lock
without restoring an environment from cache. Semantic lane metadata selects `agents` for standard lanes and `omnicore` for
the OmniCore/MinIO lane; both extras resolve cleanly together in `backend/uv.lock`
(with `omnicoreagent==0.6.1`, `litellm==1.111.1`, and `openai==3.61.0`) and are
installed together in the unified release backend image. The reusable CLI contract keeps its
independent Go verification and build, while its Backend Ruff checks, isolated
runner and five pytest groups use the pinned, frozen `agents` environment.
The reusable MCP real-API job runs its OpenAPI subprocess, isolated runner, API
server and administrator bootstrap from the frozen Backend environment. Both
lifecycle suites run in the separately locked adapter environment, because its
MCP SDK differs from the Backend agent SDK. Fixture environment construction and
the isolated-database guard execute in a Backend subprocess; API assertions remain
in the adapter test process. The wheel-install independence check remains separate.
Each matrix job then starts MinIO.
Authorization preflight asserts the lock-selected Ruff `0.15.22`, then runs
source-wide lint and docstring checks once for the selected run. The
runner discovers, validates and collects the full canonical inventory before
executing its one lane; the complete aggregate independently recollects and
validates complete execution.
There is no duplicate standalone inventory pass in each matrix job.
Each lane receives a distinct
runner-created database and role plus a distinct MinIO prefix custody record.
All nine shared-foundation jobs run in separate MinIO containers and create,
probe, and remove distinct buckets with distinct run prefixes. Only `omnicore_sdk`
uses the fixed `workstream-artifacts` bucket for its existing S3 traffic proof.
The isolated-runner self-tests remain in the canonical manifest as the explicit
`admin_runner_self_test` execution kind. The lane orchestrator runs only those
nodes directly with the admin URL while stripping application database URLs;
every ordinary node remains behind isolated-runner custody and never receives
the admin credential.

Backend listens to `ready_for_review` and `converted_to_draft` so feedback
switches between separately named draft and required checks without an empty commit.
Check names use event state even if scope planning fails. Agent Gates remains independent and runs repository process and
documentation checks for each PR head; protected-branch review rules enforce
exact-head human approval. Superseded runs for the same PR are cancelled.

Each matrix job uploads an artifact named for GitHub's checked-out PR merge-tree
SHA, lane and numeric run attempt, containing its manifest, lane evidence,
isolation record, and coverage data. On complete runs, the `full-suite` job
runs with a fail-closed dependency guard, downloads available diagnostic
bundles, then rejects any failed, cancelled, or skipped matrix result before
fan-in. Fan-in selects the highest numeric attempt available for each of the 25 declared
lanes from separately downloaded artifact directories. It rejects malformed,
foreign or future attempt names and never falls back from an incomplete or
corrupt latest bundle to an older passing one. For the selected bundles it
requires byte-identical manifests and heads, verifies every bound digest, and
rejects symlinks or surplus lanes.

MinIO consumers receive the
successful producer's explicit attempt identity: a failed-only retry may use
that same-head earlier artifact, never a future attempt or foreign tree.

After fan-in, independent validation rejects missing, duplicated, foreign,
deselected, unexpectedly skipped, interrupted, or partially completed nodes.
It also binds the exact head, manifest, per-lane isolation metadata, evidence,
and coverage-file SHA-256 digests. Only then are exactly the expected regular,
non-symlink coverage files copied byte-for-byte for one literal
`coverage combine`. Percentages are diagnostic, with no global or subsystem
floor. The real API contract drill remains a separate isolated invocation inside
the full backend aggregate. The stable required `test` status contains no database
or artifact work; it accepts only successful required component/aggregate results. Draft results
cannot fulfill this required context.

### Evidence bundle

Each executed lane uploads one seven-day bundle per attempt, and the final job
uploads the reconciled `.ci/test-lanes` tree and downloaded diagnostics under its
own attempt-specific artifact name. Older diagnostic artifacts are preserved.
Its summary
records the exact head, canonical node count, 16 lane results, elapsed time,
and raw-file digests. Per-lane evidence records collected, completed, skipped,
and deselected exact node IDs plus the bound resource-isolation metadata and
coverage digest. Resource metadata is mode `0600`, omits credentials, and proves
database, role, bucket, prefix, probe, and cleanup custody.
Redacted lane logs are uploaded for diagnosis but are not trusted fan-in or
coverage evidence.
If startup or provisioning fails before isolation metadata exists, the failed
lane records null metadata fields, a nonzero exit, and interrupted custody; it
cannot satisfy independent validation or be mistaken for successful proof.

The validator accepts only safe repository-local regular files and exact schema
keys. It rejects symlinks, traversal, stale heads, digest drift, unexpected
lanes, zero collection, incomplete execution, resource cleanup failure, and
coverage tampering before coverage combination.

### Failure diagnosis and reruns

- Collection or collection-validation failure: inspect the canonical manifest,
  lane assignment, and exact checked-out-tree binding. No execution evidence is valid.
- Lane failure: inspect the named private log and evidence result; confirm its
  database/role and MinIO namespace cleanup without exposing credentials.
- Execution-validation failure: inspect node reconciliation, isolation metadata,
  and raw coverage digests before considering the test output.
- API contract or evidence-integrity failure: the required job remains failed;
  lane completion cannot compensate. A lower coverage percentage is not a failure.

After diagnosing a transient failure on the same exact head, rerun only failed
jobs and their dependents with `gh run rerun RUN_ID --failed`; avoid the bare
whole-workflow rerun command for that case. Successful lanes not rerun retain
their previous attempt's evidence, while a rerun lane's newest bundle must
independently pass all existing checks. The required aggregate job selects those
bundles and revalidates the complete exact-head union. A failed, cancelled or
skipped required job still blocks fan-in. Never edit or upload evidence
manually. A repeated timeout requires diagnosis rather than retries until green.
Review submission or dismissal does not rerun Backend because
it does not change the tested tree. A new PR commit starts a new run and cancels
the superseded same-PR run. Every new commit requires complete evidence because
its head and digests differ. Each lane bundle records its job-start epoch;
missing or malformed timing fails the final evidence step. Hosted evidence
records whole Backend wall time from the earliest selected lane start, lane
aggregate/slowest execution timing, and whether
the recorded eight-minute threshold was met. Five minutes remains an aspirational
goal, not the threshold of the `timing_target_met` evidence field. Timing uses
the same bundle selection as evidence. On a retry this wall time includes the wait between selected attempts;
it is not fresh-run execution latency. When the repository owner explicitly accepts
a measured target miss at the human merge checkpoint, that performance result
does not override otherwise passing correctness, custody, service-contract,
API, and complete-execution gates. Coverage is diagnostic only. Never skip
nodes or add a silent fallback to meet the target.

A source push or base-branch change creates a different current tree and
requires fresh CI; prior same-head retry evidence cannot be carried forward.
The content-addressed MinIO cache can remove the measured 145-second image
rebuild when its exact Docker context, Backend workflow and runner platform are
unchanged. It does not solve observed 17-minute queue waits or near-deadline lanes
and does not promise a five-minute Backend completion time.

## Retired changed-scope behavior mutation

The hosted `Behavior Mutation Gate` is temporarily removed. Its callable-wide
selection mutated unchanged executable lines whenever a small declaration or
callable fragment changed, creating blockers that could not be resolved by the
owning behavior assertions without implementation snapshots or gate bypasses.

Backend semantic lanes, lint, docstring checks, service-contract proof,
internal reviews, CodeRabbit, and human merge approval remain required.
Test-coverage percentages are diagnostic only; the percentage floors and four
duplicate coverage-only reruns are retired. The
mutation policy, claim schema, examples, pinned manifest, and prior evidence
remain in the repository as design input for a future changed-line-aware gate.
They are not active contribution requirements. Behavior-mutation enforcement
must not resume until a fresh changed-line-aware plan is approved and proves
that unchanged executable lines cannot block a declaration-only change.

### Behavior ownership catalogue foundation

The replacement foundation is a read-only engineering QA catalogue under
`.ci/behavior-ownership/`. Its canonical `partition.v1.json` assigns every
eligible non-`__init__` module to exactly one population group and binds the
protected-base commit plus a digest over the assignment authority. Validation
rejects missing, relocated, duplicated, modified, branch-local, or incomplete
partitions.

Run its commands from `backend/`:

```bash
.venv/bin/python -m scripts.behavior_ownership inventory
.venv/bin/python -m scripts.behavior_ownership generate --group auth
.venv/bin/python -m scripts.behavior_ownership validate
```

The generator is deterministic and emits only `candidate` records. Candidates
never satisfy reviewed ownership or activate a gate. Reviewed executable
records bind exact AST callables, pytest nodes, outcomes, boundaries, and
reviewers. `structural_only` records require a reviewed reason, cannot contain
callable or test fields, and fail validation when the target contains an
executable callable or module-level runtime behavior such as calls, branches,
loops, raises, awaits, mutation, I/O, SQL, validators, or other side effects.
Until population and a separately approved changed-line reactivation chunk are
complete, Backend lanes and real API integration checks remain the hosted
test authority; no percentage quota substitutes for meaningful behavior proof.

### Local coverage-context evidence

Coverage contexts can suggest which exact tests execute a callable, but they do
not prove assertions or establish reviewed ownership. Generate one temporary,
non-catalogue artifact from a clean committed tree:

```bash
cd backend
tmp_dir=$(mktemp -d)
trap 'rm -rf "$tmp_dir"' EXIT
.venv/bin/python -m scripts.behavior_ownership context-evidence \
  --target backend/scripts/behavior_ownership.py \
  --test-module tests/test_behavior_ownership.py \
  --output "$tmp_dir/context-evidence.json"
.venv/bin/python -m scripts.behavior_ownership validate-context-evidence \
  --input "$tmp_dir/context-evidence.json"
```

The command reuses semantic-lane pytest collection and completion custody,
rejects dirty trees, skipped/deselected/partial execution, stale heads,
overwrite attempts, digest drift, runs over two minutes, and artifacts over 10
MiB. The private output contains only exact Git/test/callable/line metadata and
its digest. It contains no environment values, credentials, payloads, logs, or
database values; keep it outside `.ci/behavior-ownership/` and do not commit it.
The catalogue validator never consumes this artifact, and no workflow or
required check invokes the command.

Only pytest `|run` coverage contexts count as callable-execution evidence.
Fixture setup and teardown coverage is intentionally excluded because it does
not prove that the test body exercised the callable.

## Module-boundary validation

Run the modular-monolith boundary gate from the repository root:

```bash
PYTHONPATH=backend backend/.venv/bin/python backend/scripts/module_boundaries.py validate --protected-base origin/main
```

It checks the canonical 12-module registry, exact protected non-AUTH private
edges, public API leaks, unknown modules, cyclic public dependencies,
dynamic-import hiding, and agreement with the WS-AUTH-003 ledger. The edge
inventory is temporary recovery evidence; do not add an edge to make a feature
pass. Remove the dependency through the owning module's typed public API.
The sole non-ledgered owner-private composition exception is the exact
`backend/app/adapters/<owner>/__init__.py` file importing that same owner's
private implementation to construct typed public ports. Nested adapter files
and cross-owner private imports remain scanned and must be repaired or remain
exact protected-base debt.
