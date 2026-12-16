# Workstream Engineering Index

This is durable navigation, not an active-work queue. Read GitHub for open PRs
and transient review state. Read [`docs/roadmap_status.md`](../docs/roadmap_status.md)
for current product capability.

| Initiative | Durable disposition | Next usable boundary |
|---|---|---|
| [WS-SUBMIT-001](initiatives/WS-SUBMIT-001/OVERVIEW.md) | Planned | Single-request raw-ZIP API/CLI, 500 MiB MCP Workstream upload authorizations, dedicated Celery workers, 3-node KVM SmolVM runner scaling/failover (`2026-12-15` live AWS proof), and hosted AWS proof (`human_review_required=false`, PRE rejection, POST revision, runner-outage recovery, and aged rejected S3 cleanup in `WS-SUBMIT-001/OVERVIEW.md`; hosted `human_review_required=true` public API two-actor `needs_revision -> v2 -> accept` drill in `WS-REV-001/OVERVIEW.md`, commit `35813bb549bf`) are deployed. Remaining: cold-capacity/latency qualification. |
| [WS-EXEC-001](initiatives/WS-EXEC-001/OVERVIEW.md) | Complete | Self-hosted Smol microVM lifecycle, typed upload/download intake, runner image discovery, fail-closed cache/`requirement_id` gates, and hosted AWS proof cover both policy branches, recovery, and 3-node KVM SmolVM runner scaling/failover (`2026-12-15` live AWS proof). |
| [WS-GHPROOF-001](initiatives/WS-GHPROOF-001/OVERVIEW.md) | Planned | Checker-owned forge selection (04A) separates project proof parsing from scoped fact retrieval; completed evaluations bind selection, facts, and material evidence. Next: hosted credentials and project drill; fetched-byte custody and broader routing remain distinct scope. |
| [WS-AGENT-001](initiatives/WS-AGENT-001/OVERVIEW.md) | Planned | Neutral document tools plus OpenAI Agents SDK and OmniCoreAgent guide-setup qualifications are delivered through the consolidated `/setup` API and durable worker, and live-AI `mode: "assistant"` guide setup (`openai/gpt-5.6-luna` via OpenRouter) was proven live on hosted AWS on `2026-12-15`. Remaining: broader model-provider operational hardening. |
| [WS-DB-002](initiatives/WS-DB-002/OVERVIEW.md) | Complete | Shared UUIDv7 record generation, native-UUID relationships, and clean squashed v0.1 migration baseline (`0001_v01_baseline` + active v0.1 migrations). |
| [WS-MCP-002](initiatives/WS-MCP-002/OVERVIEW.md) | Planned | `134` MCP tools across 16 modules (including consolidated `/setup`, `10` human-review and `#580` operator review-lifecycle tools, `workstream_task_skip`, 500 MiB upload authorizations, and client-safe flattened `inputSchema`) are merged on `main` (GHCR rollout pending for `#580`). Next: Finance MCP tools and broader external agent client qualification. |
| [WS-CLI-001](initiatives/WS-CLI-001/OVERVIEW.md) | Planned | `134` Go CLI commands (including `13` human-review and `#580` operator review-lifecycle commands, `task skip`, unified `publish`, headless `login --device --store file`, contribution/audit exports, and opt-in `workstream tui`, with retired `operations artifact readiness` removed) are delivered and documented in `docs/cli_command_reference.md`. Remaining: independent human approval and public GitHub Releases publication (`#562`) and Finance CLI commands. |
| [WS-ARCH-001](initiatives/WS-ARCH-001/OVERVIEW.md) | Planned | Single-request submission, durable POST execution, Operator recovery, `#580` public Operator `joint_lifecycle_release_control` API/CLI/MCP (GHCR rollout pending), and both `human_review_required=false` (hosted proof in `WS-SUBMIT-001/OVERVIEW.md` / `WS-EXEC-001/OVERVIEW.md`) and `human_review_required=true` (hosted public API two-actor `needs_revision -> v2 -> accept` drill in `WS-REV-001/OVERVIEW.md`, commit `35813bb549bf`) are delivered. Remaining: future setup-fault handling. |
| [WS-ART-001](initiatives/WS-ART-001/OVERVIEW.md) | Planned | Verified S3/MinIO custody, single-request intake, age-eligible rejected-source cleanup, and `8` Operator artifact diagnostic/retry routes are deployed and proven on hosted AWS S3 (retired CLI `artifact readiness` removed). Remaining: setup-fault handling. |
| [WS-AUTH-001](initiatives/WS-AUTH-001/OVERVIEW.md) | Planned | External Flow Identity OIDC verification, exact fixed-router custody, independent `submitter`/`reviewer` project grants, human-review decision authority, and `8` Operator artifact routes are deployed and proven on hosted AWS. Remaining: future role/action extensions as Finance CLI/MCP and release-control APIs land. |
| [WS-CON-001](initiatives/WS-CON-001/OVERVIEW.md) | Planned | Immutable submitter (`accepted_submission`) and reviewer (`completed_review`) `ContributionRecord` rows, frozen `CompensationAward` rows, cursor-paginated exports, and `35` `/api/v1/finance/*` + `4` `/api/v1/compensation/awards/*` backend routes (Paystack `test` mode) are merged. Remaining: Paystack live-mode payout qualification and Finance CLI/MCP exposure. |
| [WS-AUTH-003](initiatives/WS-AUTH-003/OVERVIEW.md) | Planned | Canonical source facts, scoped `joint_lifecycle_release_control`, and `#580` public Operator API/CLI/MCP are merged on `main` (hosted GHCR rollout pending). |
| [WS-POL-003](initiatives/WS-POL-003/OVERVIEW.md) | Planned | Consolidated `/setup` (`assistant` / `manager_authored`), strict `min=1 / max=1` human PRE/POST image selection, runner-cache/`requirement_id` gates, and both policy branches are deployed and proven on hosted AWS (`manager_authored` at `35813bb549bf`; live-AI `mode: "assistant"` proven `2026-12-15` with OpenRouter `openai/gpt-5.6-luna`). |
| [WS-REV-001](initiatives/WS-REV-001/OVERVIEW.md) | Complete | Shared `FinalAcceptance`, scoped lifecycle control, and the full human contribution-review lifecycle (`HR-A`..`HR-F`) are implemented across backend API (`11` routes), durable workers, Go CLI (`11` commands), and MCP (`8` tools). Hosted AWS public API proof (`2026-12-05`, commit `35813bb549bf`, `OVERVIEW.md`) covers `needs_revision -> v2 -> accept`; `reject -> ready`, deadline expiry, CLI, and MCP review flows are verified in local PostgreSQL tests. |
| [WS-QUAL-002](initiatives/WS-QUAL-002/OVERVIEW.md) | Planned | Populate subsystem ownership before changed-line mutation work. |
| [WS-QUAL-003](initiatives/WS-QUAL-003/OVERVIEW.md) | Planned | Audit and prune test proof, add missing safety cases, decompose oversized test modules. |
| [WS-XINT-002](initiatives/WS-XINT-002/OVERVIEW.md) | Planned | Remaining ART/AUTH activation edges only. |
| [WS-XINT-003](initiatives/WS-XINT-003/OVERVIEW.md) | Planned | Core REV lifecycle and `#580` public release-control API/CLI/MCP are complete on `main` (hosted GHCR rollout pending); remaining cross-initiative edge covers Finance live-mode payout cutover. |
| WS-POL-002 | Superseded | Future guide inference belongs to WS-POL-003; reframe remaining executor work against current specifications. |
| WS-POL-001 | Complete | Follow-up belongs to current ART, POL, REV, or CON initiatives. |
| WS-QUAL-001 | Superseded | Percentage gates retired by [WS-QUAL-003-16](initiatives/WS-QUAL-003/WS-QUAL-003-16.md); full behavior/integration proof remains blocking; mutation rollout remains retired. |
| WS-CI-001 | Complete | Further CI optimization requires fresh measured work. |
| WS-CI-002 | Complete | Preserve protected-branch review authority. |
| WS-CI-003 | Superseded | Commitrail replaces triple projection and post-merge repair. |
| WS-CI-004 | Complete | Commitrail preserves exact-target and impact-routed review. |
| WS-CI-005 | Complete | Reviewer contracts incorporate its evidence; add only reusable escaped-failure classes. |
| WS-DB-001 | Complete | Extend the v0.1 baseline through bounded migrations. |
| WS-SEC-001 | Complete | Handle future alerts as fresh bounded changes. |
| WS-DOCS-001 | Complete | Keep the complete v0.1 roadmap synchronized with merged capability changes. |
| WS-DOCS-002 | Complete | Preserve canonical Workstream terminology. |
| WS-XINT-001 | Complete | Owner initiatives implement remaining boundaries. |
| WS-AUTH-002 | Complete | Future lint changes are independently bounded. |
| FN-ART-002 | Stopped | Reconsider for a later version only through explicit future intent. |
| WS-ENG-001–008 | Superseded | Historical evidence remains in Git history. |
| [WS-ENG-009](initiatives/WS-ENG-009/OVERVIEW.md) | Complete | Scoped reviewer improvements applied; whole-product stress and cold-capacity testing remain separate release gates. |

Git history is authoritative if this durable index conflicts with a merged
change; inspect GitHub for transient work. Update an affected row when its
durable disposition or next usable boundary changes.
