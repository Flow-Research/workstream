#!/usr/bin/env python3
"""Atomically roll out digest-pinned Workstream hosted images with rollback."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import http.client
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

DEFAULT_GHCR_PREFIX = "ghcr.io/flow-research/workstream"
_DIGEST_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]*@sha256:[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{12,40}$")
_ENV_LINE_RE = re.compile(r"^\s*([A-Z0-9_]+)\s*=\s*(.*)$")


def _strip_matching_quotes(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


class RolloutError(RuntimeError):
    """Raised when hosted rollout inputs or execution fail closed."""


def validate_digest_image(label: str, image: str) -> str:
    """Require an immutable repository@sha256:<64-hex> image reference."""
    value = image.strip()
    if not _DIGEST_IMAGE_RE.fullmatch(value):
        raise RolloutError(f"{label} must be a digest-qualified repository@sha256:... reference")
    return value


def parse_env_map(text: str) -> dict[str, str]:
    """Read active KEY=VALUE entries from a release.env file, matching preflight normalization."""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(raw_line)
        if match:
            values[match.group(1)] = _strip_matching_quotes(match.group(2))
    return values


def compute_image_updates(
    current_env: dict[str, str],
    *,
    backend_image: str,
    mcp_image: str | None = None,
) -> dict[str, str]:
    """Select exact image keys to update based on the host's configured profile."""
    backend = validate_digest_image("backend_image", backend_image)
    updates: dict[str, str] = {"WORKSTREAM_BACKEND_IMAGE": backend}
    if current_env.get("WORKSTREAM_MODEL_PROXY_IMAGE"):
        updates["WORKSTREAM_MODEL_PROXY_IMAGE"] = backend
    if mcp_image and current_env.get("WORKSTREAM_MCP_IMAGE"):
        updates["WORKSTREAM_MCP_IMAGE"] = validate_digest_image("mcp_image", mcp_image)
    return updates


def render_updated_env(original_text: str, updates: dict[str, str]) -> str:
    """Surgically replace only active image digest lines while preserving everything else."""
    replaced: set[str] = set()
    output_lines: list[str] = []
    for line in original_text.splitlines():
        match = _ENV_LINE_RE.match(line)
        if match and match.group(1) in updates:
            key = match.group(1)
            output_lines.append(f"{key}={updates[key]}")
            replaced.add(key)
        else:
            output_lines.append(line)
    missing = set(updates) - replaced
    if missing:
        raise RolloutError(f"release.env is missing required keys: {', '.join(sorted(missing))}")
    return "\n".join(output_lines) + "\n"


def atomic_write_preserving_mode(path: Path, content: str) -> None:
    """Write updated env file atomically while preserving its existing file mode."""
    mode = path.stat().st_mode & 0o777
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _run(argv: list[str], *, cwd: Path | None = None) -> None:
    completed = subprocess.run(argv, cwd=cwd, check=False)  # noqa: S603
    if completed.returncode != 0:
        raise RolloutError(f"command exited with {completed.returncode}: {' '.join(argv)}")


def _capture(argv: list[str], *, cwd: Path | None = None) -> str:
    completed = subprocess.run(  # noqa: S603
        argv,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RolloutError(
            f"command exited with {completed.returncode}: {' '.join(argv)}: {completed.stderr.strip()}"
        )
    return completed.stdout.strip()


def _check_health(port: str) -> None:
    url = f"http://127.0.0.1:{port}/api/v1/health"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310
            if response.status != 200:
                raise RolloutError(f"healthcheck returned HTTP {response.status}")
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise RolloutError(f"healthcheck failed for {url}: {exc}") from exc


def resolve_ghcr_digests(
    *,
    source_dir: Path,
    current_env: dict[str, str],
    registry_prefix: str = DEFAULT_GHCR_PREFIX,
    commit: str | None = None,
    runner=_run,
    capturer=_capture,
) -> tuple[str, str | None]:
    """Pull sha-<commit> tags from GHCR and return immutable @sha256: digests."""
    resolved_commit = (commit or capturer(["git", "-C", str(source_dir), "rev-parse", "HEAD"])).lower()
    if not _COMMIT_RE.fullmatch(resolved_commit):
        raise RolloutError(f"invalid commit SHA: {resolved_commit!r}")
    short_sha = resolved_commit[:12]
    prefix = registry_prefix.rstrip("/")

    def pull_and_digest(repo_name: str) -> str:
        tag = f"{prefix}/{repo_name}:sha-{short_sha}"
        runner(["docker", "pull", tag])
        digest = capturer(["docker", "inspect", "--format", "{{index .RepoDigests 0}}", tag])
        return validate_digest_image(repo_name, digest)

    backend_digest = pull_and_digest("backend")
    mcp_digest = pull_and_digest("mcp") if current_env.get("WORKSTREAM_MCP_IMAGE") else None
    return backend_digest, mcp_digest


def rollout(
    *,
    env_file: Path,
    source_dir: Path,
    backend_image: str | None = None,
    mcp_image: str | None = None,
    from_ghcr: bool = False,
    registry_prefix: str = DEFAULT_GHCR_PREFIX,
    commit: str | None = None,
    dry_run: bool = False,
    allow_post_migration_rollback: bool = False,
    runner=_run,
    capturer=_capture,
    health_checker=_check_health,
) -> dict[str, str]:
    """Pull images, update release.env, migrate, restart safely, and roll back when schema-safe."""
    env_file = env_file.resolve()
    source_dir = source_dir.resolve()
    if not env_file.is_file():
        raise RolloutError(f"env file does not exist: {env_file}")
    compose_py = source_dir / "deploy" / "hosted" / "compose.py"
    if not compose_py.is_file():
        raise RolloutError(f"compose.py not found under source_dir: {compose_py}")

    original_text = env_file.read_text(encoding="utf-8")
    current_env = parse_env_map(original_text)

    if from_ghcr:
        backend_image, mcp_image = resolve_ghcr_digests(
            source_dir=source_dir,
            current_env=current_env,
            registry_prefix=registry_prefix,
            commit=commit,
            runner=runner,
            capturer=capturer,
        )
    elif not backend_image:
        raise RolloutError("provide either --from-ghcr or --backend-image")

    updates = compute_image_updates(
        current_env,
        backend_image=backend_image,
        mcp_image=mcp_image,
    )
    rendered = render_updated_env(original_text, updates)
    if dry_run:
        return updates

    if not from_ghcr:
        for image in sorted(set(updates.values())):
            runner(["docker", "pull", image])

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = env_file.with_name(f"{env_file.name}.bak.{timestamp}")
    shutil.copy2(env_file, backup_path)
    atomic_write_preserving_mode(env_file, rendered)

    compose_base = [sys.executable, str(compose_py), "--env-file", str(env_file)]
    api_port = current_env.get("WORKSTREAM_API_HOST_PORT") or "8000"
    migrated = False
    try:
        runner([*compose_base, "migrate"], cwd=source_dir)
        migrated = True
        runner([*compose_base, "stop"], cwd=source_dir)
        runner(
            [*compose_base, "up", "--detach", "--wait", "--wait-timeout", "120"],
            cwd=source_dir,
        )
        health_checker(api_port)
    except BaseException as rollout_exc:
        if not migrated or allow_post_migration_rollback:
            try:
                atomic_write_preserving_mode(env_file, original_text)
                runner([*compose_base, "resume"], cwd=source_dir)
            except BaseException as rollback_exc:
                raise RolloutError(
                    f"rollout failed ({rollout_exc}) and rollback recovery also failed ({rollback_exc})"
                ) from rollback_exc
        else:
            print(
                f"rollout failed after forward-only migration; keeping {env_file} and backup "
                f"{backup_path} (repair forward or pass --allow-post-migration-rollback only "
                "when the prior image is verified schema-compatible)",
                file=sys.stderr,
            )
        raise
    return updates


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--from-ghcr", action="store_true")
    parser.add_argument("--registry-prefix", default=DEFAULT_GHCR_PREFIX)
    parser.add_argument("--commit", default=None)
    parser.add_argument("--backend-image", default=None)
    parser.add_argument("--mcp-image", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--allow-post-migration-rollback",
        action="store_true",
        help="Restore the previous release.env and resume even after migrate completed (use only when prior image is schema-compatible).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        updates = rollout(
            env_file=args.env_file,
            source_dir=args.source_dir,
            backend_image=args.backend_image,
            mcp_image=args.mcp_image,
            from_ghcr=args.from_ghcr,
            registry_prefix=args.registry_prefix,
            commit=args.commit,
            dry_run=args.dry_run,
            allow_post_migration_rollback=args.allow_post_migration_rollback,
        )
    except RolloutError as exc:
        print(f"hosted rollout failed: {exc}", file=sys.stderr)
        return 1
    for key, value in sorted(updates.items()):
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
