# Make Workstream HTML notification emails readable in mobile dark mode

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Welcome emails (project role grants and system/project admin role grants) and post-submit feedback emails render with high-contrast light-on-dark typography in mobile/desktop dark mode while preserving their light-mode design.

## Intent

Fix unreadable dark text on dark backgrounds when viewing Workstream welcome and feedback emails in mobile dark mode (Apple Mail, Gmail, Outlook).

## Current behavior

`backend/app/modules/authorization/welcome_email.py` and `backend/app/modules/tasks/post_submit_routing/feedback_email.py` render HTML without `<head>`, `color-scheme` meta tags, `@media (prefers-color-scheme: dark)` CSS, or a solid header background fallback, causing mobile mail clients in dark mode to invert card backgrounds while keeping inline dark text dark.

## Bounded change

### Allowed

- `backend/app/modules/authorization/welcome_email.py`
- `backend/app/modules/tasks/post_submit_routing/feedback_email.py`
- `backend/tests/authorization/test_welcome_email.py`
- `.commitrail/changes/email-dark-mode-readability.md`

### Not allowed

- Changing email delivery triggers, authorization guards, or outbox payload contracts.

## Design and decisions

- Add `<head>` with `color-scheme: light dark` + `supported-color-schemes: light dark`, `@media (prefers-color-scheme: dark)` and Outlook `[data-ogsc]`/`[data-ogsb]` overrides for background, card, heading, body, muted, metadata, footer, and code-block classes.
- Add `background-color:#0f172a;` solid fallback before `linear-gradient(...)` on the dark header cell and a hidden preheader summary for clean mobile inbox previews.
- Remove fragile HTML string `.replace()` for system-scoped admin grants in `welcome_email.py` so dark-mode classes apply uniformly across all grant types.

## Acceptance criteria

- [x] Welcome emails (project & system admin grants, submitter & reviewer grants) and post-submit feedback emails include `color-scheme` meta tags, dark-mode CSS overrides, solid dark header fallback, and hidden preheader.
- [x] Existing welcome email tests and new dark-mode HTML tests pass.
- [x] Lint, boundary, markdown link, stale wording, and Commitrail checks pass.

## Risk and review routing

- Risk class: L2 (HTML presentation in notification emails only; no schema, auth, or transport changes)
- Required reviewers: QA
- Human review focus: Visual contrast of light and dark palette tokens in `welcome_email.py` and `feedback_email.py`.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| Welcome and feedback email dark-mode HTML tests pass | `pytest tests/authorization/test_welcome_email.py` | Passed | Client-specific rendering across all mobile mail apps. |
| Lint and repo hygiene pass | `ruff check`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, `check_commitrail_records.py` | Passed | Hosted CI. |

## Review findings

None.
