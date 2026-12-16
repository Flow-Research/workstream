# fix-cli-release-publish-artifact-download — Extract verified CLI release artifact flat into release-verified

- Initiative: None
- Durable disposition: Complete
- Intended merge outcome: Add `merge-multiple: true` to the `actions/download-artifact` step in `.github/workflows/cli-release.yml`'s `publish` job so the single verified `artifact-ids` download extracts flat into `${{ runner.temp }}/release-verified` instead of nesting an extra `<artifact-name>/` directory that fails `scripts/package_cli_release.py verify`.

## Intent

During the live `cli-v0.1.2` publish run (`49720215470`, job `153170721670`), `actions/download-artifact@v4` downloaded `artifact-ids: ${{ needs.assemble.outputs.artifact_id }}` with its default `merge-multiple: false`, which extracted the 5 verified release files inside a nested subdirectory (`$RUNNER_TEMP/release-verified/cli-release-verified-<commit>-attempt-1/`). The immediately following `scripts/package_cli_release.py verify --out "$RUNNER_TEMP/release-verified"` step failed closed with `ValueError: non-file release asset`.

## Bounded change

### Allowed

- Create this standalone Commitrail change record `.commitrail/changes/fix-cli-release-publish-artifact-download.md`.
- Add `merge-multiple: true` to the `publish` job's `actions/download-artifact` step in `.github/workflows/cli-release.yml`.
- Add a focused regression test in `scripts/test_package_cli_release.py` protecting that exact download configuration.

### Not allowed

- No weakening of `scripts/package_cli_release.py verify`, `scripts/check_cli_release_controls.py`, the `cli-release` environment gate, or tag protection rules.
- No changes to `docs/roadmap_status.md` (CI bugfix only; no capability status change).

## Acceptance criteria

- [x] `.github/workflows/cli-release.yml` sets `merge-multiple: true` on the `publish` job's `artifact-ids` download into `${{ runner.temp }}/release-verified`.
- [x] `scripts/test_package_cli_release.py` protects the flat extraction configuration without relaxing `verify()`'s `non-file release asset` guard.
- [x] All unit tests and repository Commitrail/doc gates pass cleanly.

## Risk and review routing

- Risk class: L1 (release workflow file)
- Required reviewers: `ci_integrity`
- Human review focus: Confirm `merge-multiple: true` only flattens the single verified `artifact-ids` download without weakening checksum, tag, commit, or `cli-release` environment verification.

## Evidence

| Claim | Command or proof | Result | Remaining uncertainty |
|---|---|---|---|
| CLI release unit tests pass | `PYTHONPATH=scripts python3 -m unittest scripts/test_package_cli_release.py scripts/test_cli_release_controls.py -v` | Verified | Live GitHub Actions `publish` execution happens when `CLI Release` is re-dispatched after merge |
| Agent gates and Commitrail pass | `PYTHONPATH=. python3 -m unittest scripts/test_lightweight_agent_gates.py && python3 scripts/check_commitrail_records.py --base-ref origin/main` | Verified | None |

## Review findings

Internal `ci_integrity` review found no blocking issues; artifact ID binding, checksum/tag verification, and `cli-release` environment controls remain unchanged. One low-risk follow-up note (`CI-CLI-REL-001`): the regression test checks the exact `download-artifact` YAML block rather than structural YAML parsing.

## Reconciliation

- Current-source reconciliation: Based on merged `origin/main` (`ace0ccb839a8b742b5fb9416b77701564f0237a5`). No `docs/roadmap_status.md` impact.
- Next usable boundary: After merging this fix, re-dispatch `CLI Release` (`workflow_dispatch`, `tag=cli-v0.1.2`) on `main` and approve the `cli-release` deployment to publish `cli-v0.1.2`.
