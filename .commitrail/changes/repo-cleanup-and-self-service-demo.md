# repo-cleanup-and-self-service-demo — Relocate root finance spec, tidy stale doc wording, and add local + hosted self-service demo sandbox

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Relocate the misplaced root `workstream_finance_exec.md` into `docs/spec_finance_fulfillment.md` with updated active references, update stale Finance/agent-loop doc summaries, ignore `.demo/`, and ship a zero-dependency local and hosted self-service demo sandbox (`scripts/demo_sandbox.py`, unit tests, and `docs/engineering/demo-and-evaluation.md`) linked from `README.md` and `docs/README.md`.

## Intent

Workstream v0.1 is feature-complete across its backend API, isolated checker runtime, Finance fulfillment module, Go CLI, and MCP server, and is entering self-service alpha evaluation. Two gaps remain for independent evaluators and new contributors:

1. **Repository root and documentation hygiene:** The `226 KB` Finance specification (`workstream_finance_exec.md`) still sits in the repository root rather than `docs/`, `backend/app/modules/finance/README.md` still states it "does not yet expose Finance routes", and `docs/engineering/local-agent-loop.md` still describes guide compilation as a "placeholder step".
2. **Self-service end-to-end demo (local and hosted):** Anyone arriving at the repository needs a turnkey, zero-hand-holding way to spin up a complete local Workstream stack with deterministic checkers (no LLM key or external identity provider required) OR evaluate an existing hosted HTTPS Workstream deployment through real public APIs, CLI, and MCP without requiring manual assistance from the repo maintainer.

## Current behavior

- `workstream_finance_exec.md` lives at the repository root and is referenced from `backend/app/modules/finance/README.md`, `backend/app/modules/finance/contracts/README.md`, and `docs/decision_0016_contribution_compensation_boundary.md`.
- `backend/app/modules/finance/README.md` still reports Finance routes and fulfillment workers as unexposed.
- `docs/engineering/local-agent-loop.md` contains an obsolete placeholder banner stating guide compilation is undecided.
- Local and hosted evaluation requires stitching together manual steps across `local-pilot.md`, `local-agent-loop.md`, `cli/README.md`, and `examples/incident_summary/`.

## Bounded change

### Allowed

- Create this standalone Commitrail change record `.commitrail/changes/repo-cleanup-and-self-service-demo.md`.
- Relocate `workstream_finance_exec.md` to `docs/spec_finance_fulfillment.md` and update active references in `backend/app/modules/finance/README.md`, `backend/app/modules/finance/contracts/README.md`, `docs/decision_0016_contribution_compensation_boundary.md`, and `docs/README.md`.
- Update stale status/placeholder prose in `backend/app/modules/finance/README.md` and `docs/engineering/local-agent-loop.md`.
- Add `.demo/` to `.gitignore`.
- Add `scripts/demo_sandbox.py` (stdlib-only local + hosted self-service sandbox and end-to-end walkthrough runner), `scripts/test_demo_sandbox.py` (stdlib host-side unit tests), and `backend/tests/projects/guide_compilation/test_demo_rules_contract.py` (registered in `backend/scripts/test_lane_catalogue.py`, validating generated demo rules/qualification/registry specs against real Pydantic models).
- Add `docs/engineering/demo-and-evaluation.md` documenting both the local Docker sandbox and hosted HTTPS evaluation workflows, and link it from `README.md` and `docs/README.md`.

### Not allowed

- No production backend, schema, migration, authorization, checker-runtime, CLI, MCP, or CI workflow behavior changes.
- No Workstream-owned passwords, auth bypasses, hardcoded secrets, private host IPs, or personal emails.
- No deletion of actively tested/allowlisted files (`docker-compose.agent-loop.yml`, `docker-compose.submission-feedback-email.yml`, or `docs/reference_specs/`).
- No modification to `docs/roadmap_status.md` (this PR adds developer/evaluator tooling and cleans doc placement without changing any delivered v0.1 product capability or hosted deployment state).

## Design and decisions

- **Pure stdlib demo runner (`scripts/demo_sandbox.py`):** Uses only the Python 3.10+ standard library plus the Docker CLI so evaluators need zero host virtualenvs or pip installs.
- **Honest local vs hosted scope (reuse existing owners):** Local `up` orchestrates `docker-compose.yml` (`--profile backend`, optional `--with-finance`) via an isolated `.demo/demo.env` (never overwriting root `.env` or mounting the host Docker socket), reuses `backend/scripts/issue_local_flow_token.py`, `bootstrap_access_administrator.py`, and `provision_local_service_actors.py`, transitions the review lifecycle to `live`, and registers deterministic `examples/incident_summary` PRE/POST specs. Local `walkthrough` defaults to `--mode control-plane`, proving the complete governance lifecycle for both `ReviewPolicy` branches (`human_review_required=false` and `true`), deterministic `manager_authored` guide compilation, PRE/POST policy approval, guide activation, and task publish/claim/skip/re-claim without requiring an LLM key or KVM microVM runner. Live ZIP submission and isolated Smol microVM PRE/POST evaluation are clearly scoped to `hosted-walkthrough --full` (or stacks connected to an mTLS Smol runner + `WORKSTREAM_SUBMISSION_EXECUTION_PROFILE` + `submission-finalizer`).
- **Strict secret & transport hygiene:** `.demo/` is gitignored and created `0700`; generated env/token files are written atomically with `0600` permissions and verified non-symlink/owner-only on read; secrets/tokens are never printed to stdout/stderr; bearer tokens are sent only to origin-only `https://` or loopback `http://` URLs with redirects refused and localhost proxies bypassed.
- **Safe hosted evaluation (`hosted-walkthrough`):** Defaults to `--read-only` against any HTTPS deployment (e.g. `https://workstream.flowresearch.tech`) using standard Flow Identity bearer tokens (`workstream login --device` / `WORKSTREAM_TOKEN`), with an explicit opt-in `--full` multi-actor project drill mode.

## Acceptance criteria

- [x] `workstream_finance_exec.md` is relocated to `docs/spec_finance_fulfillment.md` with zero broken markdown links or corrupted paths across the repository.
- [x] `backend/app/modules/finance/README.md`, `backend/app/modules/finance/contracts/README.md`, and `docs/engineering/local-agent-loop.md` no longer contain stale pre-delivery/placeholder claims.
- [x] `scripts/demo_sandbox.py` supports `up`, `status`, `walkthrough`, `hosted-walkthrough`, and `down` using Python stdlib only, with atomic `0600` secret files, symlink/permission checks on read, gitignored `.demo/`, origin-only loopback/HTTPS URL enforcement, no-redirect transport, and zero token printing.
- [x] `scripts/test_demo_sandbox.py` passes cleanly and covers security boundaries, redirect refusal, file permissions, deterministic ZIP/rules/registry/qualification builders, `_register_checker` (`entry_digest`), Finance `ContributorEarningsSummaryResponse` parsing, and hosted walkthrough HTTP flows.
- [x] `docs/engineering/demo-and-evaluation.md` provides complete, accurate, standalone local and hosted evaluation instructions linked from `README.md` and `docs/README.md`.
- [x] All repository link, wording, authorization-doc, artifact-contract, review-contract, and Commitrail checks pass cleanly.

## Risk and review routing

- Risk class: L2
- Required reviewers: `qa`, `security`, `documentation`
- Human review focus: Verify `scripts/demo_sandbox.py` never weakens auth, leaks secrets, or sends tokens to unsafe origins, and verify `docs/engineering/demo-and-evaluation.md` enables an independent evaluator to run local or hosted demos without maintainer assistance.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Demo sandbox unit tests pass | `PYTHONPATH=. python3 -m unittest scripts/test_demo_sandbox.py -v` | Verified (`14` tests OK) | Full local Docker `up` depends on host Docker daemon availability |
| Repo doc, link, wording, and Commitrail gates pass | `python3 scripts/check_markdown_links.py && python3 scripts/check_stale_workstream_wording.py && python3 scripts/check_stale_artifact_contracts.py && python3 scripts/check_stale_authorization_docs.py && python3 scripts/check_stale_review_contracts.py && python3 scripts/check_commitrail_records.py --base-ref origin/main` | Verified | None |
| Lightweight agent-gate unit tests pass | `PYTHONPATH=. python3 -m unittest scripts/test_lightweight_agent_gates.py` | Verified (`31` tests OK) | None |
| Live hosted read-only smoke test passes | `python3 scripts/demo_sandbox.py hosted-walkthrough --read-only --api-url https://workstream.flowresearch.tech` | Verified (`/health=ok`, `/ready=ready`) | Multi-actor `hosted-walkthrough --full` requires 4 distinct hosted role tokens and registered `incident_summary` entries |

## Review findings

Internal `qa`, `security`, and `documentation` reviewers inspected candidate `76bd0c7fb` and identified concrete findings, all batched and resolved in the follow-up candidate:

- **`QA-001` (High, resolved):** Removed broken Unix-socket `docker-compose.agent-loop.yml` local runner assumption (`backend` uses mTLS `WORKSTREAM_EXTERNAL_RUNNER_ENDPOINTS` + `WORKSTREAM_SUBMISSION_EXECUTION_PROFILE` + `submission-finalizer`); scoped local `up`/`walkthrough` cleanly to `docker-compose.yml` (`--mode control-plane` proving full governance & both `ReviewPolicy` branches without Docker-socket mount or KVM runner) and scoped live ZIP submission PRE/POST microVM execution honestly to `hosted-walkthrough --full` (or explicitly attached Smol runners).
- **`QA-002` (High, resolved):** Removed `/work/input` path token from `build_manager_authored_rules()` prose so it satisfies `_UNSAFE_MODEL_TEXT`, and added unit test coverage against the unsafe-path regex.
- **`QA-003` (High, resolved):** Fixed `_register_checker()` to read `entry_digest` from `ExternalCheckerRegistryEntry` and added a unit test using the canonical response schema.
- **`QA-004` (High, resolved):** Updated `_setup_demo_project()` role-grant payload to send canonical `QualificationAvailabilitySnapshot` (`availability: "unavailable"`, `reference_ids: []`, `unavailable_reason: "no_record"`) and added a unit test.
- **`QA-005` (Medium, resolved):** Fixed `/api/v1/finance/me/earnings` parsing and unit test mock to match `ContributorEarningsSummaryResponse` instead of `items`, and documented local `WORKSTREAM_SOURCE_INSTANCE_ID` HTTP 503 behavior cleanly.
- **`QA-006` (Low, resolved):** Wrapped subprocess/OS/JSON errors into `DemoError`, included all relevant profiles in `cmd_down`, logged reuse notice on `cmd_up` reruns, and expanded `scripts/test_demo_sandbox.py`.
- **`SEC-001` (Medium, resolved):** Added `_NoRedirectHandler` (refuses HTTP 3xx redirects so `Authorization: Bearer` is never forwarded) and loopback `ProxyHandler({})` to `ApiClient`, with a `302` redirect unit test.
- **`SEC-002` (Low, resolved):** Hardened `safe_api_url()` to reject userinfo `@`, non-root path prefixes, query strings, and fragments, with unit tests.
- **`SEC-003` (Low, resolved):** Made `write_private_text()` atomic via `NamedTemporaryFile` + `chmod 0600` + `os.replace()`, enforced `0700` across newly created state directories, and added `read_private_text()` with `O_NOFOLLOW` + group/other permission rejection and unit tests.
- **`DOC-001` (High, resolved):** Corrected Go CLI commands in `README.md` and `docs/engineering/demo-and-evaluation.md` (`workstream operations review lifecycle status`, `workstream operations checker registry read`, `workstream finance me earnings`, `workstream finance me bank-accounts list`).
- **`DOC-002` (High, resolved):** Added `export WORKSTREAM_CREDENTIAL_STORE=file` for headless `--store file`, replaced system-admin `workstream project list` with `workstream me projects`, and replaced the inaccurate `"encrypted"` wording with `"opt-in 0600 session file"`.
- **`DOC-003` (Medium, resolved):** Replaced the accidental `backend/app/Celery workers/finance.py` artifact on line 151 of `docs/spec_finance_fulfillment.md`.
- **`DOC-004` (Low, resolved):** Switched to `.demo/tokens/submitter.env` before `workstream tui` in `docs/engineering/demo-and-evaluation.md` and refreshed stale lines 21–22 in `backend/app/modules/finance/contracts/README.md`.

External CodeRabbit review on PR #756 (`f5a7516f6`) identified 12 additional improvements, all batched and resolved in the follow-up commit:

- Isolated Compose subprocesses from ambient `COMPOSE_*` / `WORKSTREAM_*` shell vars and passed explicit `-p <project>` (`scripts/demo_sandbox.py`).
- Guarded `down --purge` with an ownership marker (`.workstream-demo-sandbox`) and owned-only file deletion so unrelated directories can never be deleted.
- Made `hosted-walkthrough --read-only` and `--full` mutually exclusive, validated reviewer identity before mutating auto-accept, and fixed the unauthenticated token hint.
- Separated non-executable control-plane checker entries from runner-backed local `--mode full|auto-accept|human-review` modes, verified `pre_submission_checker_failed` + `summary_missing` on HTTP 422, and routed `walkthrough --json` progress to `stderr`.
- Added `backend/tests/projects/guide_compilation/test_demo_rules_contract.py` (real backend Pydantic contract test) and mirrored the full `_UNSAFE_MODEL_TEXT` regex across all nested prose fields in `scripts/test_demo_sandbox.py`.
- Clarified Finance Celery outbox handler delivery status in `backend/app/modules/finance/README.md`, assistant setup boundary in `docs/engineering/demo-and-evaluation.md`, and separate PRE/POST checker registration in `docs/engineering/local-agent-loop.md`.

## Reconciliation

- Current-source reconciliation: Based on merged `origin/main` (`e165b422a43ad1f43a88058c78fc9bb40746a09d`). No roadmap capability status changes; `docs/roadmap_status.md` intentionally unchanged.
- Next usable boundary: Independent evaluators can run local Docker control-plane demos or hosted HTTPS demos directly from `README.md` and `docs/engineering/demo-and-evaluation.md`.
- Remaining risks: None beyond normal host Docker availability for local `up`.
