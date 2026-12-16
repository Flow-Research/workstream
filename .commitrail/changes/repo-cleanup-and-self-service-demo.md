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
- Add `scripts/demo_sandbox.py` (stdlib-only local + hosted self-service sandbox and end-to-end walkthrough runner) and `scripts/test_demo_sandbox.py` (unit tests covering secret/permission handling, URL safety, deterministic payload/ZIP builders, and HTTP walkthrough logic).
- Add `docs/engineering/demo-and-evaluation.md` documenting both the local Docker sandbox and hosted HTTPS evaluation workflows, and link it from `README.md` and `docs/README.md`.

### Not allowed

- No production backend, schema, migration, authorization, checker-runtime, CLI, MCP, or CI workflow behavior changes.
- No Workstream-owned passwords, auth bypasses, hardcoded secrets, private host IPs, or personal emails.
- No deletion of actively tested/allowlisted files (`docker-compose.agent-loop.yml`, `docker-compose.submission-feedback-email.yml`, or `docs/reference_specs/`).
- No modification to `docs/roadmap_status.md` (this PR adds developer/evaluator tooling and cleans doc placement without changing any delivered v0.1 product capability or hosted deployment state).

## Design and decisions

- **Pure stdlib demo runner (`scripts/demo_sandbox.py`):** Uses only the Python 3.10+ standard library plus the Docker CLI so evaluators need zero host virtualenvs or pip installs.
- **Reuse existing owners and scripts:** Local `up` orchestrates existing `docker-compose.yml` + `docker-compose.agent-loop.yml` via an isolated `.demo/demo.env` (never overwriting root `.env`), reuses `backend/scripts/issue_local_flow_token.py`, `bootstrap_access_administrator.py`, and `provision_local_service_actors.py`, and builds the deterministic `examples/incident_summary/` checker image (zero OpenRouter/LLM key required).
- **Strict secret & transport hygiene:** `.demo/` is gitignored and created `0700`; generated env/token files are written atomically with `0600` permissions; secrets/tokens are never printed to stdout/stderr; bearer tokens are sent only to `https://` or loopback `http://` origins.
- **Real public-API proof for both `ReviewPolicy` branches:** `walkthrough` exercises both `human_review_required=false` (PRE rejection -> POST failure -> revision -> automatic `FinalAcceptance` without fabricated `Review`) and `human_review_required=true` (reviewer lease claim -> `needs_revision` with blocking finding -> multipart v2 resubmission with `finding_responses` -> `accept` -> submitter & reviewer `ContributionRecord`s) plus Finance self-service reads.
- **Safe hosted evaluation (`hosted-walkthrough`):** Defaults to `--read-only` against any HTTPS deployment (e.g. `https://workstream.flowresearch.tech`) using standard Flow Identity bearer tokens (`workstream login --device` / `WORKSTREAM_TOKEN`), with an explicit opt-in `--full` multi-actor project drill mode.

## Acceptance criteria

- [x] `workstream_finance_exec.md` is relocated to `docs/spec_finance_fulfillment.md` with zero broken markdown links across the repository.
- [x] `backend/app/modules/finance/README.md` and `docs/engineering/local-agent-loop.md` no longer contain stale pre-delivery/placeholder claims.
- [x] `scripts/demo_sandbox.py` supports `up`, `status`, `walkthrough`, `hosted-walkthrough`, and `down` using Python stdlib only, with `0600` secret files, gitignored `.demo/`, loopback/HTTPS URL enforcement, and zero token printing.
- [x] `scripts/test_demo_sandbox.py` passes cleanly and covers security boundaries, file permissions, deterministic ZIP/rules/registry builders, and local + hosted walkthrough HTTP flows.
- [x] `docs/engineering/demo-and-evaluation.md` provides complete, standalone local and hosted evaluation instructions linked from `README.md` and `docs/README.md`.
- [x] All repository link, wording, authorization-doc, artifact-contract, review-contract, and Commitrail checks pass cleanly.

## Risk and review routing

- Risk class: L2
- Required reviewers: `qa`, `security`, `documentation`
- Human review focus: Verify `scripts/demo_sandbox.py` never weakens auth, leaks secrets, or sends tokens to unsafe origins, and verify `docs/engineering/demo-and-evaluation.md` enables an independent evaluator to run local or hosted demos without maintainer assistance.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Demo sandbox unit tests pass | `PYTHONPATH=. python3 -m unittest scripts/test_demo_sandbox.py -v` | Verified (`11` tests OK) | Local Docker `up` depends on host Docker daemon root `/var/lib/docker` |
| Repo doc, link, wording, and Commitrail gates pass | `python3 scripts/check_markdown_links.py && python3 scripts/check_stale_workstream_wording.py && python3 scripts/check_stale_artifact_contracts.py && python3 scripts/check_stale_authorization_docs.py && python3 scripts/check_stale_review_contracts.py && python3 scripts/check_commitrail_records.py --base-ref origin/main` | Verified | None |
| Lightweight agent-gate unit tests pass | `PYTHONPATH=. python3 -m unittest scripts/test_lightweight_agent_gates.py` | Verified (`31` tests OK) | None |
| Live hosted read-only smoke test passes | `python3 scripts/demo_sandbox.py hosted-walkthrough --read-only --api-url https://workstream.flowresearch.tech` | Verified (`/health=ok`, `/ready=ready`) | Full local Docker build depends on local daemon resources |

## Review findings

Pending internal `qa`, `security`, and `documentation` review on the clean candidate commit.

## Reconciliation

- Current-source reconciliation: Based on merged `origin/main` (`e165b422a43ad1f43a88058c78fc9bb40746a09d`). No roadmap capability status changes; `docs/roadmap_status.md` intentionally unchanged.
- Next usable boundary: Independent evaluators can run local Docker or hosted HTTPS demos directly from `README.md` and `docs/engineering/demo-and-evaluation.md`.
- Remaining risks: Local Docker Compose overlay assumes Docker's default `/var/lib/docker` data root (documented clearly in `docs/engineering/demo-and-evaluation.md` and checked by `scripts/demo_sandbox.py up`).
