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

AGENTS_DIGEST = "ghcr.io/flow-research/workstream/backend-agents@sha256:" + "a" * 64
OMNICORE_DIGEST = "ghcr.io/flow-research/workstream/backend-omnicore@sha256:" + "b" * 64
MCP_DIGEST = "ghcr.io/flow-research/workstream/mcp@sha256:" + "c" * 64
OLD_BACKEND = "ghcr.io/flow-research/workstream/backend-agents@sha256:" + "1" * 64
OLD_PROXY = "ghcr.io/flow-research/workstream/backend-agents@sha256:" + "2" * 64
OLD_MCP = "ghcr.io/flow-research/workstream/mcp@sha256:" + "3" * 64


class HostedRolloutTests(unittest.TestCase):
    def test_validate_digest_image_rejects_tags(self) -> None:
        with self.assertRaises(rollout_mod.RolloutError):
            rollout_mod.validate_digest_image("backend", "ghcr.io/org/app:latest")
        with self.assertRaises(rollout_mod.RolloutError):
            rollout_mod.validate_digest_image("backend", "ghcr.io/org/app@sha256:short")
        self.assertEqual(
            rollout_mod.validate_digest_image("backend", AGENTS_DIGEST),
            AGENTS_DIGEST,
        )

    def test_selects_omnicore_backend_but_keeps_agents_for_model_proxy(self) -> None:
        updates = rollout_mod.compute_image_updates(
            {
                "WORKSTREAM_PROJECT_AGENT_RUNTIME": "omnicore_agent",
                "WORKSTREAM_BACKEND_IMAGE": OLD_BACKEND,
                "WORKSTREAM_MODEL_PROXY_IMAGE": OLD_PROXY,
                "WORKSTREAM_MCP_IMAGE": OLD_MCP,
            },
            backend_agents_image=AGENTS_DIGEST,
            backend_omnicore_image=OMNICORE_DIGEST,
            mcp_image=MCP_DIGEST,
        )
        self.assertEqual(
            updates,
            {
                "WORKSTREAM_BACKEND_IMAGE": OMNICORE_DIGEST,
                "WORKSTREAM_MODEL_PROXY_IMAGE": AGENTS_DIGEST,
                "WORKSTREAM_MCP_IMAGE": MCP_DIGEST,
            },
        )

    def test_skips_unconfigured_optional_images(self) -> None:
        updates = rollout_mod.compute_image_updates(
            {
                "WORKSTREAM_PROJECT_AGENT_RUNTIME": "openai_agents_sdk",
                "WORKSTREAM_BACKEND_IMAGE": OLD_BACKEND,
            },
            backend_agents_image=AGENTS_DIGEST,
            backend_omnicore_image=OMNICORE_DIGEST,
            mcp_image=MCP_DIGEST,
        )
        self.assertEqual(updates, {"WORKSTREAM_BACKEND_IMAGE": AGENTS_DIGEST})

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
                if "backend-agents:" in tag:
                    return AGENTS_DIGEST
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
            self.assertIn(f"WORKSTREAM_BACKEND_IMAGE={AGENTS_DIGEST}", updated)
            self.assertIn(f"WORKSTREAM_MODEL_PROXY_IMAGE={AGENTS_DIGEST}", updated)
            self.assertIn(f"WORKSTREAM_MCP_IMAGE={MCP_DIGEST}", updated)

            pulled = [cmd for cmd in commands if cmd[:2] == ["docker", "pull"]]
            self.assertEqual(
                pulled,
                [
                    ["docker", "pull", "ghcr.io/flow-research/workstream/backend-agents:sha-abcdef123456"],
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

    def test_rollout_restores_backup_and_resumes_on_healthcheck_failure(self) -> None:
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
                    backend_agents_image=AGENTS_DIGEST,
                    backend_omnicore_image=OMNICORE_DIGEST,
                    runner=fake_runner,
                    health_checker=failing_health,
                )

            self.assertEqual(env_file.read_text(encoding="utf-8"), original)
            self.assertEqual(commands[-1][-1], "resume")


if __name__ == "__main__":
    unittest.main()
