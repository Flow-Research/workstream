# Task Template

## Title

`<task title>`

## Project

`<project name>`

## Source

- source type: `manual | markdown_import | csv_import | json_import`
- source reference:
- source payload hash:
- import batch id:

## Guide Version

`<guide version>`

## Status

`DRAFT`

## Task Size

`small | medium | large`

Creation defaults to `small` only when size is omitted. Explicit null is invalid.
The recorded size is immutable; difficulty does not determine it. Financial terms
come from the governing ContributionPolicy, without task-local price overrides.

## Difficulty

`<easy | medium | hard | expert>`

## Estimated Time

`<minutes>`

## Task Type

`<task type>`

## Skill Tags

- `<skill>`

## Description

Describe the work to be done.

## Output Notes

Describe task-specific work in human terms when the description needs more
detail. Machine-enforced required files, evidence, hashes, packaging, and
forbidden artifacts are defined by the active project
`SubmissionArtifactPolicy` and locked project `PreSubmitCheckerPolicy`, not by
task fields.

## Acceptance Criteria

- Criterion 1
- Criterion 2
- Criterion 3

## Rejection Criteria

- Criterion 1

## Submission Artifact Policy Context

These values are stamped from the active project policy bundle during
screening. Task creators do not provide submission artifact requirement fields
directly.

- guide source snapshot id:
- guide source snapshot hash:
- effective project submission artifact policy id:
- effective project submission artifact policy hash:
- project pre-submit checker policy id:
- project pre-submit checker bundle hash:

## Governing Contribution Policy Snapshot

These values are server-owned. The task locks the guide-bound
ContributionPolicyVersion before it becomes claimable; TaskAssignment copies
that exact lock and task creators do not provide award fields directly.
Publication cannot change existing work. A successful checker or human
`needs_revision` preparation may atomically rebase the continuing Task and
TaskAssignment to the complete current guide context for the next submission
attempt. Checker preparation is implemented; genuine human Review integration
remains #554 work. Earlier immutable attempts retain their original policy.

- submitter contribution policy version id:
- contribution type: `accepted_submission`
- compensation mode: `compensated | unpaid`
- immutable award definitions when compensated:

## Deadline

`<date/time>`

## Notes

Any project-specific constraints.
