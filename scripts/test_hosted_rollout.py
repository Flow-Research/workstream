"""Unit tests for deploy/hosted/rollout.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROLLOUT_PATH = ROOT / "deploy" / "hosted" / "rollout.py"
SPEC = importlib.util.spec_from_file_location("hosted_rollout", ROLLOUT_PATH)
assert SPEC is not None and SPEC.loader is not None
rollout_mod = importlib.util.module_from_spec(SPEC)
sys.modules["hosted_rollout"] = rollout_mod
SPEC.loader.exec_module(rollout_mod)

BACKEND_DIGEST = "ghcr.io/flow-research/workstream/backend@sha256:" + "a" * 64
MCP_DIGEST = "ghcr.io/flow-research/workstream/mcp@sha256:" + "c" * 64
OLD_BACKEND = "ghcr.io/flow-research/workstream/backend@sha256:" + "1" * 64
OLD_PROXY = "ghcr.io/flow-research/workstream/backend@sha256:" + "2" * 64
OLD_MCP = "ghcr.io/flow-research/workstream/mcp@sha256:" + "3" * 64


class HostedRolloutTests(unittest.TestCase):
    def test_validate_digest_image_rejects_tags(self) -> None:
        with self.assertRaises(rollout_mod.RolloutError):
            rollout_mod.validate_digest_image("backend", "ghcr.io/org/app:latest")
        with self.assertRaises(rollout_mod.RolloutError):
            rollout_mod.validate_digest_image("backend", "ghcr.io/org/app@sha256:short")
        self.assertEqual(
            rollout_mod.validate_digest_image("backend", BACKEND_DIGEST),
            BACKEND_DIGEST,
        )

    def test_updates_unified_backend_model_proxy_and_mcp(self) -> None:
        updates = rollout_mod.compute_image_updates(
            {
                "WORKSTREAM_PROJECT_AGENT_RUNTIME": "omnicore_agent",
                "WORKSTREAM_BACKEND_IMAGE": OLD_BACKEND,
                "WORKSTREAM_MODEL_PROXY_IMAGE": OLD_PROXY,
                "WORKSTREAM_MCP_IMAGE": OLD_MCP,
            },
            backend_image=BACKEND_DIGEST,
            mcp_image=MCP_DIGEST,
        )
        self.assertEqual(
            updates,
            {
                "WORKSTREAM_BACKEND_IMAGE": BACKEND_DIGEST,
                "WORKSTREAM_MODEL_PROXY_IMAGE": BACKEND_DIGEST,
                "WORKSTREAM_MCP_IMAGE": MCP_DIGEST,
            },
        )

    def test_skips_unconfigured_optional_images(self) -> None:
        updates = rollout_mod.compute_image_updates(
            {
                "WORKSTREAM_PROJECT_AGENT_RUNTIME": "openai_agents_sdk",
                "WORKSTREAM_BACKEND_IMAGE": OLD_BACKEND,
            },
            backend_image=BACKEND_DIGEST,
            mcp_image=MCP_DIGEST,
        )
        self.assertEqual(updates, {"WORKSTREAM_BACKEND_IMAGE": BACKEND_DIGEST})

    def test_rollout_from_ghcr_resolves_digests_and_runs_health_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compose_py = root / "deploy" / "hosted" / "compose.py"
            compose_py.parent.mkdir(parents=True)
            compose_py.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            env_file = root / "release.env"
            original = (
                "# Operator release config\n"
                "COMPOSE_PROJECT_NAME=workstream-release\n"
                "WORKSTREAM_API_HOST_PORT=8010\n"
                f"WORKSTREAM_BACKEND_IMAGE={OLD_BACKEND}\n"
                f"WORKSTREAM_MODEL_PROXY_IMAGE={OLD_PROXY}\n"
                f"WORKSTREAM_MCP_IMAGE={OLD_MCP}\n"
                "WORKSTREAM_PROJECT_AGENT_RUNTIME=openai_agents_sdk\n"
            )
            env_file.write_text(original, encoding="utf-8")
            env_file.chmod(0o600)

            commands: list[list[str]] = []
            health_ports: list[str] = []

            def fake_runner(argv: list[str], *, cwd: Path | None = None) -> None:
                commands.append(argv)

            def fake_capturer(argv: list[str], *, cwd: Path | None = None) -> str:
                if argv[:2] == ["git", "-C"]:
                    return "abcdef1234567890abcdef1234567890abcdef12"
                tag = argv[-1]
                if "backend:" in tag:
                    return BACKEND_DIGEST
                if "mcp:" in tag:
                    return MCP_DIGEST
                raise AssertionError(f"unexpected inspect tag: {tag}")

            rollout_mod.rollout(
                env_file=env_file,
                source_dir=root,
                from_ghcr=True,
                runner=fake_runner,
                capturer=fake_capturer,
                health_checker=health_ports.append,
            )

            self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(health_ports, ["8010"])
            updated = env_file.read_text(encoding="utf-8")
            self.assertIn("# Operator release config", updated)
            self.assertIn(f"WORKSTREAM_BACKEND_IMAGE={BACKEND_DIGEST}", updated)
            self.assertIn(f"WORKSTREAM_MODEL_PROXY_IMAGE={BACKEND_DIGEST}", updated)
            self.assertIn(f"WORKSTREAM_MCP_IMAGE={MCP_DIGEST}", updated)

            pulled = [cmd for cmd in commands if cmd[:2] == ["docker", "pull"]]
            self.assertEqual(
                pulled,
                [
                    ["docker", "pull", "ghcr.io/flow-research/workstream/backend:sha-abcdef123456"],
                    ["docker", "pull", "ghcr.io/flow-research/workstream/mcp:sha-abcdef123456"],
                ],
            )
            compose_cmds = [cmd[4:] for cmd in commands if cmd[:2] != ["docker", "pull"]]
            self.assertEqual(
                compose_cmds,
                [
                    ["migrate"],
                    ["stop"],
                    ["up", "--detach", "--wait", "--wait-timeout", "120"],
                ],
            )

    def test_whitespace_and_quoted_env_entries_match_preflight_normalization(self) -> None:
        raw = (
            "  WORKSTREAM_BACKEND_IMAGE = " + f'"{OLD_BACKEND}"\n'
            f"WORKSTREAM_MCP_IMAGE = '{OLD_MCP}'\n"
            'WORKSTREAM_PROJECT_AGENT_RUNTIME = "omnicore_agent"\n'
        )
        parsed = rollout_mod.parse_env_map(raw)
        self.assertEqual(parsed["WORKSTREAM_BACKEND_IMAGE"], OLD_BACKEND)
        self.assertEqual(parsed["WORKSTREAM_MCP_IMAGE"], OLD_MCP)
        self.assertEqual(parsed["WORKSTREAM_PROJECT_AGENT_RUNTIME"], "omnicore_agent")

        updates = rollout_mod.compute_image_updates(
            parsed,
            backend_image=BACKEND_DIGEST,
            mcp_image=MCP_DIGEST,
        )
        rendered = rollout_mod.render_updated_env(raw, updates)
        self.assertIn(f"WORKSTREAM_BACKEND_IMAGE={BACKEND_DIGEST}", rendered)
        self.assertIn(f"WORKSTREAM_MCP_IMAGE={MCP_DIGEST}", rendered)

    def test_rollout_restores_backup_when_migrate_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compose_py = root / "deploy" / "hosted" / "compose.py"
            compose_py.parent.mkdir(parents=True)
            compose_py.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            env_file = root / "release.env"
            original = (
                f"WORKSTREAM_BACKEND_IMAGE={OLD_BACKEND}\n"
                "WORKSTREAM_PROJECT_AGENT_RUNTIME=openai_agents_sdk\n"
            )
            env_file.write_text(original, encoding="utf-8")

            commands: list[list[str]] = []

            def fake_runner(argv: list[str], *, cwd: Path | None = None) -> None:
                commands.append(argv)
                if argv[-1] == "migrate":
                    raise rollout_mod.RolloutError("migration failed")

            with self.assertRaises(rollout_mod.RolloutError):
                rollout_mod.rollout(
                    env_file=env_file,
                    source_dir=root,
                    backend_image=BACKEND_DIGEST,
                    runner=fake_runner,
                )

            self.assertEqual(env_file.read_text(encoding="utf-8"), original)
            self.assertEqual(commands[-1][-1], "resume")

    def test_rollout_preserves_forward_only_env_after_migration_unless_explicitly_allowed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compose_py = root / "deploy" / "hosted" / "compose.py"
            compose_py.parent.mkdir(parents=True)
            compose_py.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            env_file = root / "release.env"
            original = (
                f"WORKSTREAM_BACKEND_IMAGE={OLD_BACKEND}\n"
                "WORKSTREAM_PROJECT_AGENT_RUNTIME=openai_agents_sdk\n"
            )
            env_file.write_text(original, encoding="utf-8")

            commands: list[list[str]] = []

            def fake_runner(argv: list[str], *, cwd: Path | None = None) -> None:
                commands.append(argv)

            def failing_health(_port: str) -> None:
                raise rollout_mod.RolloutError("healthcheck failed")

            with self.assertRaises(rollout_mod.RolloutError):
                rollout_mod.rollout(
                    env_file=env_file,
                    source_dir=root,
                    backend_image=BACKEND_DIGEST,
                    runner=fake_runner,
                    health_checker=failing_health,
                )

            self.assertIn(f"WORKSTREAM_BACKEND_IMAGE={BACKEND_DIGEST}", env_file.read_text(encoding="utf-8"))
            self.assertNotEqual(commands[-1][-1], "resume")

            # Explicit opt-in restores prior release.env and resumes.
            env_file.write_text(original, encoding="utf-8")
            commands.clear()
            with self.assertRaises(rollout_mod.RolloutError):
                rollout_mod.rollout(
                    env_file=env_file,
                    source_dir=root,
                    backend_image=BACKEND_DIGEST,
                    allow_post_migration_rollback=True,
                    runner=fake_runner,
                    health_checker=failing_health,
                )

            self.assertEqual(env_file.read_text(encoding="utf-8"), original)
            self.assertEqual(commands[-1][-1], "resume")


if __name__ == "__main__":
    unittest.main()
