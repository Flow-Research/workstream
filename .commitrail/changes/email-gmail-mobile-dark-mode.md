# Gmail Mobile Dark-Mode-Safe Email Templates

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: All Workstream transactional HTML emails (admin role welcome, project role welcome, post-submission feedback, and human-review revision feedback) remain high-contrast and legible in Gmail iOS/Android dark mode, Apple Mail dark mode, Outlook dark mode, and light mode.

## Intent

Eliminate dark-on-dark and washed-out contrast in Gmail mobile dark mode across every Workstream HTML email template.

## Bounded change

- Allowed files:
  - `backend/app/modules/authorization/welcome_email.py`
  - `backend/app/modules/tasks/post_submit_routing/feedback_email.py`
  - `backend/app/core/config.py`
  - `backend/tests/authorization/test_welcome_email.py`
  - `backend/tests/test_config.py`
  - `backend/tests/test_audit.py`
  - `backend/tests/authorization/setup_finalization/test_catalogue.py`
  - `.commitrail/changes/email-gmail-mobile-dark-mode.md`
- Prohibited changes:
  - No changes to email trigger logic, recipients, authorization, or worker queues.

## Acceptance criteria

- Neither `welcome_email.py` nor `feedback_email.py` uses dark/gradient header banners with white text or dark inline CLI code blocks that Gmail mobile mis-inverts.
- All 4 email builders use high-contrast light surfaces (`#ffffff` header with 4px top accent bar, `#111827` headings, `#1f2937`/`#374151` text, `#f3f4f6` code block with `#111827` text) plus `@media (prefers-color-scheme: dark)` and `[data-ogsc]`/`[data-ogsb]` overrides for Apple Mail and Outlook.
- Unit tests, ruff, and hygiene checks pass.

## Risk and review routing

- Risk class: L1 (Presentation / Email HTML)
- Roadmap impact: None — email readability fix.
- Human review focus: Confirm visual legibility across both light mode and Gmail mobile dark mode.

## Evidence

- `ruff check`, `pytest backend/tests/authorization/test_welcome_email.py`, `check_markdown_links.py`, `check_stale_workstream_wording.py`, and `check_commitrail_records.py` passed.
