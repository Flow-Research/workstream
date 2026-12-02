# Resolve Flow Identity issuer-owned emails when email_verified is false

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: `POST /api/v1/admin-role-grants` and `POST /api/v1/projects/{project_id}/role-grants` resolve `target_actor_email` for any active human profile with an active canonical-issuer identity link and matching `contact_email`, even when Flow Identity does not emit `email_verified=true`.

## Intent

Fix live `404 actor_not_found` errors when granting roles by `target_actor_email` on `workstream.flowresearch.tech`, where Flow Identity populates `actor_profiles.contact_email` from verified JWTs while `actor_identity_links.email_verified` is `false`.

## Current behavior

`ActorRepository.find_active_human_ids_by_verified_email` required `ActorIdentityLink.email_verified.is_(True)`, causing every real Flow Identity user with `email_verified=false` to return `404 actor_not_found` when targeted by `target_actor_email`.

## Bounded change

### Allowed

- `backend/app/modules/actors/repository.py` (`find_active_human_ids_by_email`, dropping `email_verified=True` while preserving active human profile, active human identity link, canonical issuer scoping, and deterministic ordering)
- `backend/app/modules/authorization/router.py` (update call sites)
- `backend/tests/authorization/test_email_role_grants.py` (regression test proving `email_verified=False` resolves cleanly on both admin and project role grants, while ambiguous emails still fail closed with `409`)
- `.ci/auth-boundaries/TEST_STRUCTURE_DEBT.json` (if line hash of `router.py` updates without growing line count)
- `.commitrail/changes/email-grant-lookup-issuer-email.md`

### Not allowed

- Allowing users to edit `contact_email` inside Workstream.
- Weakening canonical issuer scoping, active-actor checks, anti-enumeration, or ambiguous-email fail-closed behavior.

## Design and decisions

- `actor_profiles.contact_email` is strictly Flow-Identity-issuer-owned (never user-editable in Workstream). Scoping lookup to `ActorProfile.status == "active"`, `ActorProfile.actor_kind == "human"`, `ActorIdentityLink.status == "active"`, `ActorIdentityLink.subject_kind == "human"`, and `ActorIdentityLink.issuer == _configured_issuer(verifier)` ensures only the canonical identity provider's active human accounts match.

## Acceptance criteria

- [x] Active human with issuer-observed `contact_email` and `email_verified=False` resolves cleanly on both `POST /api/v1/admin-role-grants` and `POST /api/v1/projects/{project_id}/role-grants`.
- [x] Ambiguous emails under the same issuer still fail closed with `409 target_actor_email_ambiguous`.
- [x] Unauthorized callers still receive identical anti-enumeration responses.
- [x] Real PostgreSQL tests, ruff, boundary checks, and Commitrail checks pass.

## Risk and review routing

- Risk class: L1 (role-grant target resolution in AUTH)
- Required reviewers: Security, QA
- Human review focus: Confirm `contact_email` remains strictly issuer-owned and `find_active_human_ids_by_email` remains scoped to active human links on the canonical issuer.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Real PostgreSQL email role grant tests pass including `email_verified=False` regression | Isolated PostgreSQL pytest on `tests/authorization/test_email_role_grants.py` | Passed | Hosted CI full suite. |
| Boundary, ruff, and Commitrail checks pass | `module_boundaries`, `authorization_boundary`, `test_structure_boundary`, `behavior_ownership`, `ruff`, `check_commitrail_records.py` | Passed | Hosted CI. |

## Review findings

None.
