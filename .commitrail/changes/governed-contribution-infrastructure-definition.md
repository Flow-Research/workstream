# governed-contribution-infrastructure-definition — Define Workstream as governed contribution infrastructure

- Initiative: None
- Durable disposition: `Planned`
- Intended merge outcome: the README opens by defining Workstream as governed
  contribution infrastructure, the other current entry documents agree, and
  the shared-protocol wording lives inside the documentation as a future
  direction.

## Intent

A new reader should learn what Workstream is today. It is governed contribution
infrastructure. It is not yet a shared protocol: no standalone versioned
specification, conformance suite, or independent implementation exists. The
engineering lead asked for the README to open with this definition and for the
protocol wording to move inside the documentation.

## Current behavior

Since `agpl-license-and-protocol-framing`, `README.md` and the entry documents
define Workstream as "a shared protocol for governed work" plus the software
that enforces it. `CONTRIBUTING.md` and `docs/decision_0001_core_scope.md` still
say "governed contribution infrastructure", so the repository carries two
definitions.

## Bounded change

### Allowed

- The `README.md` definition, its supporting paragraphs, and its documentation
  table.
- The definition in `AGENTS.md`, `docs/glossary.md`,
  `docs/product_brief.md`, `docs/product_principles.md`,
  `docs/roadmap_status.md`, `docs/workstream_reference.md`, and
  `docs/architecture_lockdown.md`.
- `docs/protocol-and-implementation.md`: describe the lifecycle rules and the
  software as they are, and the shared protocol as a future direction.
- The position of that document in the `docs/README.md` index.

### Not allowed

- Product behavior, APIs, schemas, tests, scripts, or CI.
- Capability, exposure, or deployment claims in `docs/roadmap_status.md`.
- License changes.
- Edits to earlier Commitrail records.

## Design and decisions

The README opens with the definition as the engineering lead wrote it, which is
also the repository's GitHub description. That definition names deterministic
checks and authorized review. Two sentences below it keep the rest accurate:
projects can add model-based checks, and a review policy can accept work on
passing required checks without a human reviewer. The lifecycle section is
unchanged. `AGENTS.md`, the product brief, and the technical reference
deliberately keep the wider wording "policy-governed checks, and
policy-governed acceptance".

`AGENTS.md` changes too, because it told agents to describe Workstream as a
shared protocol and to keep other wording consistent with that.

`docs/protocol-and-implementation.md` keeps its name so existing links work.
Deleting it was rejected: the formalization work it describes is still a
direction.

## Acceptance criteria

- [x] `README.md` opens with the governed contribution infrastructure definition
      and does not call Workstream a protocol.
- [x] No current document defines Workstream as a shared protocol.
- [x] The protocol is described as a future direction in
      `docs/protocol-and-implementation.md`, linked from the README.
- [x] Model-based checks and automatic acceptance stay described.
- [x] No roadmap impact: only the product definition sentence changes in
      `docs/roadmap_status.md`.

## Risk and review routing

- Risk class: `L2`
- Required reviewers: docs review.
- Human review focus: this replaces the product framing merged in PR #578.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| No document defines Workstream as a shared protocol | `rg -Ui 'shared\s+protocol' README.md AGENTS.md docs` | Only the future direction, the `AGENTS.md` instruction, and an unrelated reviewer-protocol line in `docs/engineering/commitrail.md` | None |
| Links and wording | `scripts/check_markdown_links.py` and the four `scripts/check_stale_*.py` checks | Passed | None |
| Record format | `scripts/check_commitrail_records.py` in the Agent Gates workflow | See PR | Not run locally: its dependencies were not installed |

## Review findings

An independent docs review returned PASS WITH LOW RISKS. Fixed: the README did
not say that model-based checks run only after submission, two links to the
protocol document had vague wording, and this record listed the README changes
too narrowly.

Left for a separate change because they are not about the definition:
`docs/protocol-and-implementation.md` still says award fulfillment and
payment-provider transfers are Planned, while the roadmap lists them in Paystack
test mode; `docs/workstream_reference.md` and
`docs/architecture_system_architecture.md` give older CLI command and MCP tool
counts than the README.

## Reconciliation

- Current-source reconciliation: based on `main` at `9019fe122`.
- Next usable boundary: None.
- Remaining risks: None.
