"""Unit tests for scripts/demo_sandbox.py (stdlib-only self-service demo runner)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

from scripts import demo_sandbox

# Mirror backend/app/interfaces/project_agents.py _UNSAFE_MODEL_TEXT so host-side stdlib tests
# catch path tokens, URLs, emails, credentials, and executable command names across all prose.
_UNSAFE_MODEL_TEXT = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f]|(?:https?|file|data|ssh)://|"
    r"(?:^|\s)(?:/|\\\\|\.\.?/|[a-z]:\\|[\w.-]+/[\w./-]+)|"
    r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|"
    r"\b(?:bearer\s+\S+|(?:password|secret|credential|api[_ -]?key|token)"
    r"\b\s*(?:[:=]\s*\S+|\s+(?=\S*(?:\d|[-_=+/]))\S+))|"
    r"\brequire\s*\(|\b(?:import|pip install|npm install|"
    r"curl|wget|powershell|bash|sh)\b",
    re.IGNORECASE,
)


class DemoSandboxSecurityAndBuildersTest(unittest.TestCase):
    def test_safe_api_url_enforces_https_or_loopback_origin_only(self) -> None:
        self.assertTrue(demo_sandbox.safe_api_url("https://workstream.flowresearch.tech"))
        self.assertTrue(demo_sandbox.safe_api_url("https://workstream.flowresearch.tech/"))
        self.assertTrue(demo_sandbox.safe_api_url("http://127.0.0.1:18080"))
        self.assertTrue(demo_sandbox.safe_api_url("http://localhost:8000"))
        self.assertTrue(demo_sandbox.safe_api_url("http://[::1]:8000"))

        # Reject non-loopback HTTP, embedded credentials, empty userinfo @, path/query/fragment.
        self.assertFalse(demo_sandbox.safe_api_url("http://workstream.flowresearch.tech"))
        self.assertFalse(demo_sandbox.safe_api_url("http://backend:8000"))
        self.assertFalse(demo_sandbox.safe_api_url("https://user:pass@workstream.flowresearch.tech"))
        self.assertFalse(demo_sandbox.safe_api_url("https://@workstream.flowresearch.tech"))
        self.assertFalse(demo_sandbox.safe_api_url("https://workstream.flowresearch.tech/prefix"))
        self.assertFalse(demo_sandbox.safe_api_url("https://workstream.flowresearch.tech?foo=bar"))
        self.assertFalse(demo_sandbox.safe_api_url("https://workstream.flowresearch.tech#frag"))
        self.assertFalse(demo_sandbox.safe_api_url("ftp://127.0.0.1:8000"))
        with self.assertRaises(demo_sandbox.DemoError):
            demo_sandbox.require_safe_api_url("http://example.com")

    def test_write_and_read_private_text_enforce_permissions_and_reject_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "nested" / "demo_state"
            target = state_dir / "tokens" / "manager.env"
            demo_sandbox.write_private_text(target, "export WORKSTREAM_TOKEN='secret-value'\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(state_dir.stat().st_mode), 0o700)
            self.assertIn("WORKSTREAM_TOKEN", demo_sandbox.read_private_text(target))

            # Reject world-readable files on read.
            os.chmod(target, 0o644)
            with self.assertRaises(demo_sandbox.DemoError):
                demo_sandbox.read_private_text(target)
            os.chmod(target, 0o600)

            # Reject symlinks on read and write.
            link = state_dir / "tokens" / "link.env"
            os.symlink(target, link)
            with self.assertRaises(demo_sandbox.DemoError):
                demo_sandbox.read_private_text(link)
            with self.assertRaises(demo_sandbox.DemoError):
                demo_sandbox.write_private_text(link, "nope")

    def test_generate_demo_env_produces_distinct_secrets_and_preserves_existing(self) -> None:
        first = demo_sandbox.generate_demo_env(
            project_name="ws-demo-test",
            api_port=18080,
            postgres_port=15443,
            redis_port=16389,
            minio_api_port=19010,
            minio_console_port=19011,
        )
        self.assertEqual(first["COMPOSE_FILE"], "docker-compose.yml")
        self.assertNotIn("change-me", demo_sandbox.render_env_file(first))
        self.assertEqual(
            first["WORKSTREAM_DATABASE_URL"],
            f"postgresql+asyncpg://workstream:{first['WORKSTREAM_POSTGRES_PASSWORD']}@postgres:5432/workstream",
        )
        second = demo_sandbox.generate_demo_env(
            project_name="ws-demo-test",
            api_port=18080,
            postgres_port=15443,
            redis_port=16389,
            minio_api_port=19010,
            minio_console_port=19011,
            existing=first,
        )
        self.assertEqual(
            first["WORKSTREAM_FLOW_AUTH_LOCAL_HMAC_SECRET"],
            second["WORKSTREAM_FLOW_AUTH_LOCAL_HMAC_SECRET"],
        )

    def test_parse_env_file_parses_plain_and_exported_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "manager.env"
            demo_sandbox.write_private_text(
                env_path,
                demo_sandbox.render_persona_token_env(
                    "http://127.0.0.1:18080", "tok-abc", "01900000-0000-7000-8000-000000000001", "manager"
                ),
            )
            parsed = demo_sandbox.parse_env_file(env_path)
            self.assertEqual(parsed["WORKSTREAM_API_URL"], "http://127.0.0.1:18080")
            self.assertEqual(parsed["WORKSTREAM_TOKEN"], "tok-abc")
            self.assertEqual(
                parsed["WORKSTREAM_ACTOR_PROFILE_ID"],
                "01900000-0000-7000-8000-000000000001",
            )

    def test_build_incident_registry_spec_pre_and_post(self) -> None:
        digest = demo_sandbox.deterministic_incident_source_digest()
        pre = demo_sandbox.build_incident_registry_spec("pre", digest)
        post = demo_sandbox.build_incident_registry_spec("post", digest)
        self.assertEqual(pre["phase"], "pre_submit")
        self.assertEqual(post["phase"], "post_submit")
        self.assertEqual(
            pre["input_schema"]["document"]["properties"]["requirement_id"]["const"],
            demo_sandbox.PRE_REQUIREMENT_ID,
        )
        self.assertEqual(
            post["input_schema"]["document"]["properties"]["requirement_id"]["const"],
            demo_sandbox.POST_REQUIREMENT_ID,
        )
        with self.assertRaises(ValueError):
            demo_sandbox.build_incident_registry_spec("pre", "not-a-digest")

    def test_build_incident_zip_bytes_is_deterministic(self) -> None:
        pre_missing = demo_sandbox.build_incident_zip_bytes("pre-missing")
        correct_a = demo_sandbox.build_incident_zip_bytes("correct")
        correct_b = demo_sandbox.build_incident_zip_bytes("correct")
        self.assertEqual(correct_a, correct_b)
        with zipfile.ZipFile(io.BytesIO(pre_missing)) as zf:
            self.assertEqual(zf.namelist(), ["events.jsonl"])
        with zipfile.ZipFile(io.BytesIO(correct_a)) as zf:
            self.assertEqual(zf.namelist(), ["events.jsonl", "summary.json"])

    def test_build_manager_authored_rules_passes_unsafe_text_checks(self) -> None:
        guide_bytes = (demo_sandbox.INCIDENT_EXAMPLE_DIR / "guide.md").read_bytes()
        rules = json.loads(demo_sandbox.build_manager_authored_rules(guide_bytes).decode("utf-8"))
        self.assertEqual(rules["format"], "workstream.project_guide_rules.v1")
        self.assertEqual(rules["status"], "draft_ready")
        ids = [r["suggestion_id"] for r in rules["requirements"]]
        self.assertEqual(ids, [demo_sandbox.PRE_REQUIREMENT_ID, demo_sandbox.POST_REQUIREMENT_ID])
        # Verify every prose field (including nested findings/negative_tests/setup_notes) passes _UNSAFE_MODEL_TEXT.
        prose_values: list[str] = list(rules.get("setup_notes", []))
        for finding in rules.get("findings", []):
            prose_values.append(finding["message"])
        for req in rules["requirements"]:
            spec = req["check_specification"]
            prose_values.extend(
                [
                    req["statement"],
                    req["classification_rationale"],
                    spec["evaluation_method"],
                    *(inp["purpose"] for inp in spec["inputs"]),
                    *spec["check_steps"],
                    *spec["pass_conditions"],
                    *(f["condition"] for f in spec["failure_findings"]),
                    *(f["message"] for f in spec["failure_findings"]),
                    *spec["positive_tests"],
                    *(t["scenario"] for t in spec["negative_tests"]),
                    *spec["implementation_needs"],
                    *(e["condition"] for e in spec["inability_to_evaluate"]),
                ]
            )
        for text_val in prose_values:
            self.assertIsNone(
                _UNSAFE_MODEL_TEXT.search(text_val),
                f"Prose value fails _UNSAFE_MODEL_TEXT: {text_val!r}",
            )

    def test_canonical_demo_qualification_matches_availability_snapshot_contract(self) -> None:
        qual = demo_sandbox._canonical_demo_qualification()
        for key in ("skills_snapshot", "reputation_snapshot"):
            self.assertEqual(
                set(qual[key].keys()),
                {"availability", "reference_ids", "unavailable_reason"},
            )
            self.assertEqual(qual[key]["availability"], "unavailable")

    def test_encode_multipart_submission_contains_bundle_and_finding_responses(self) -> None:
        ctype, body = demo_sandbox.encode_multipart_submission(
            b"PK\x05\x06" + b"\x00" * 18,
            [{"finding_id": "01900000-0000-7000-8000-000000000001", "response_text": "Fixed."}],
        )
        self.assertTrue(ctype.startswith("multipart/form-data; boundary=wsdemo-"))
        self.assertIn(b'name="bundle"; filename="submission.zip"', body)
        self.assertIn(b'name="finding_responses"', body)
        self.assertIn(b'"response_text": "Fixed."', body)

    def test_compose_env_and_cmd_isolate_from_ambient_shell_variables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "demo.env"
            saved = demo_sandbox.generate_demo_env(
                project_name="ws-demo-isolated",
                api_port=18099,
                postgres_port=15443,
                redis_port=16389,
                minio_api_port=19010,
                minio_console_port=19011,
            )
            demo_sandbox.write_private_text(env_file, demo_sandbox.render_env_file(saved))
            with mock.patch.dict(
                os.environ,
                {
                    "COMPOSE_PROJECT_NAME": "other-checkout",
                    "WORKSTREAM_API_HOST_PORT": "9999",
                    "DOCKER_HOST": "unix:///var/run/docker.sock",
                },
                clear=False,
            ):
                controlled = demo_sandbox._compose_env(env_file)
                cmd = demo_sandbox._compose_cmd(env_file, "ps")
            self.assertEqual(controlled["COMPOSE_PROJECT_NAME"], "ws-demo-isolated")
            self.assertEqual(controlled["WORKSTREAM_API_HOST_PORT"], "18099")
            self.assertEqual(controlled["DOCKER_HOST"], "unix:///var/run/docker.sock")
            self.assertIn("-p", cmd)
            self.assertEqual(cmd[cmd.index("-p") + 1], "ws-demo-isolated")

    def test_purge_refuses_unrelated_directory_and_cleans_owned_files_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unrelated = Path(tmp) / "unrelated"
            unrelated.mkdir()
            (unrelated / "keep.txt").write_text("important", encoding="utf-8")
            with self.assertRaises(demo_sandbox.DemoError):
                demo_sandbox._purge_demo_state_dir(unrelated)
            self.assertTrue((unrelated / "keep.txt").exists())

            # Directory with ownership marker + an extra user file preserves the user file.
            owned = Path(tmp) / "owned"
            demo_sandbox.write_private_text(owned / demo_sandbox.DEMO_OWNERSHIP_MARKER, "v1\n")
            demo_sandbox.write_private_text(owned / "tokens" / "manager.env", "export X=1\n")
            (owned / "user-notes.txt").write_text("keep me", encoding="utf-8")
            demo_sandbox._purge_demo_state_dir(owned)
            self.assertFalse((owned / demo_sandbox.DEMO_OWNERSHIP_MARKER).exists())
            self.assertFalse((owned / "tokens").exists())
            self.assertTrue((owned / "user-notes.txt").exists())

            # Pure demo directory is removed cleanly.
            clean_owned = Path(tmp) / "clean_owned"
            demo_sandbox.write_private_text(clean_owned / demo_sandbox.DEMO_OWNERSHIP_MARKER, "v1\n")
            demo_sandbox.write_private_text(clean_owned / "demo.env", "COMPOSE_PROJECT_NAME=x\n")
            demo_sandbox._purge_demo_state_dir(clean_owned)
            self.assertFalse(clean_owned.exists())

    def test_hosted_parser_rejects_simultaneous_read_only_and_full(self) -> None:
        parser = demo_sandbox.build_parser()
        with mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["hosted-walkthrough", "--read-only", "--full"])
        self.assertEqual(ctx.exception.code, 2)

    def test_verify_pre_missing_checker_failure_rejects_packet_invalid_422(self) -> None:
        demo_sandbox._verify_pre_missing_checker_failure(
            {
                "error": {
                    "code": "pre_submission_checker_failed",
                    "details": {"results": [{"findings": [{"code": "summary_missing"}]}]},
                }
            }
        )
        with self.assertRaises(demo_sandbox.DemoError):
            demo_sandbox._verify_pre_missing_checker_failure(
                {"error": {"code": "submission_packet_invalid", "details": {}}}
            )

    def test_resolve_runner_backed_checkers_refuses_synthetic_control_plane_state(self) -> None:
        parser = demo_sandbox.build_parser()
        args = parser.parse_args(["walkthrough", "--mode", "full"])
        state = {
            "checker_entries_runner_backed": False,
            "pre_checker": {"registry_entry_id": "pre-id", "registry_entry_digest": "sha256:" + "a" * 64},
            "post_checker": {"registry_entry_id": "post-id", "registry_entry_digest": "sha256:" + "b" * 64},
        }
        with self.assertRaises(demo_sandbox.DemoError):
            demo_sandbox._resolve_runner_backed_checkers(args, state)

    def test_walkthrough_json_stdout_is_pure_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / ".demo"
            demo_sandbox.write_private_text(
                state_dir / "state.json",
                json.dumps(
                    {
                        "api_url": "http://127.0.0.1:18080",
                        "pre_checker": {"registry_entry_id": "pre", "registry_entry_digest": "sha256:" + "a" * 64},
                        "post_checker": {"registry_entry_id": "post", "registry_entry_digest": "sha256:" + "b" * 64},
                    }
                ),
            )
            for role in ("manager", "finance", "submitter", "reviewer"):
                demo_sandbox.write_private_text(
                    state_dir / "tokens" / f"{role}.env",
                    demo_sandbox.render_persona_token_env("http://127.0.0.1:18080", f"tok-{role}", f"id-{role}", role),
                )
            stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(demo_sandbox, "run_control_plane_walkthrough", return_value={"ok": True}),
                mock.patch.object(
                    demo_sandbox,
                    "_check_finance_self_service",
                    return_value={"earnings": {"http_status": 503}, "bank_accounts": {"http_status": 503, "item_count": None}},
                ),
                mock.patch("sys.stdout", stdout_buf),
                mock.patch("sys.stderr", stderr_buf),
            ):
                rc = demo_sandbox.main(["walkthrough", "--state-dir", str(state_dir), "--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(stdout_buf.getvalue())
            self.assertEqual(parsed["mode"], "control-plane")
            self.assertIn("[Control Plane]", stderr_buf.getvalue())

    def test_hosted_full_validates_reviewer_before_mutating_auto_accept(self) -> None:
        args = demo_sandbox.build_parser().parse_args(
            [
                "hosted-walkthrough",
                "--full",
                "--api-url",
                "http://127.0.0.1:18080",
                "--pre-registry-entry-id",
                "pre-id",
                "--pre-registry-entry-digest",
                "sha256:" + "a" * 64,
                "--post-registry-entry-id",
                "post-id",
                "--post-registry-entry-digest",
                "sha256:" + "b" * 64,
            ]
        )
        env = {
            "WORKSTREAM_MANAGER_TOKEN": "m",
            "WORKSTREAM_FINANCE_TOKEN": "f",
            "WORKSTREAM_SUBMITTER_TOKEN": "s",
        }
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(
                demo_sandbox.ApiClient,
                "request",
                return_value=(200, {"actor_profile_id": "sub-id"}, {}),
            ),
            mock.patch.object(demo_sandbox, "run_auto_accept_branch") as mock_auto,
        ):
            with self.assertRaises(demo_sandbox.DemoError) as ctx:
                demo_sandbox.cmd_hosted_walkthrough(args)
        self.assertIn("WORKSTREAM_REVIEWER_TOKEN", str(ctx.exception))
        mock_auto.assert_not_called()


class ApiClientSecurityAndContractsTest(unittest.TestCase):
    def test_api_client_refuses_redirects_and_does_not_leak_bearer_token(self) -> None:
        redirect_target_hits: list[str | None] = []

        class TargetHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                redirect_target_hits.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()

        target_srv = HTTPServer(("127.0.0.1", 0), TargetHandler)
        target_url = f"http://127.0.0.1:{target_srv.server_port}/collect"

        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                self.send_response(302)
                self.send_header("Location", target_url)
                self.end_headers()

        redir_srv = HTTPServer(("127.0.0.1", 0), RedirectHandler)
        t1 = threading.Thread(target=target_srv.serve_forever, daemon=True)
        t2 = threading.Thread(target=redir_srv.serve_forever, daemon=True)
        t1.start()
        t2.start()
        try:
            client = demo_sandbox.ApiClient(
                f"http://127.0.0.1:{redir_srv.server_port}", "secret-bearer-token"
            )
            with self.assertRaises(demo_sandbox.DemoError) as ctx:
                client.request("GET", "/api/v1/actors/me")
            self.assertIn("Refusing HTTP 302 redirect", str(ctx.exception))
            self.assertEqual(redirect_target_hits, [])
        finally:
            redir_srv.shutdown()
            redir_srv.server_close()
            target_srv.shutdown()
            target_srv.server_close()

    def test_register_checker_reads_canonical_entry_digest_field(self) -> None:
        entry_id = "01900000-0000-7000-8000-0000000000c1"
        entry_digest = "sha256:" + "b" * 64

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                raw = json.dumps(
                    {
                        "registry_entry_id": entry_id,
                        "entry_digest": entry_digest,
                        "capability_id": demo_sandbox.CHECKER_CAPABILITY_ID,
                        "capability_version": "v1",
                        "phase": "pre_submit",
                    }
                ).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = demo_sandbox.ApiClient(f"http://127.0.0.1:{server.server_port}", "op-tok")
            spec = demo_sandbox.build_incident_registry_spec("pre", "sha256:" + "a" * 64)
            registered = demo_sandbox._register_checker(client, spec, key_salt="ws-demo")
            self.assertEqual(
                registered,
                {"registry_entry_id": entry_id, "registry_entry_digest": entry_digest},
            )
        finally:
            server.shutdown()
            server.server_close()


class HostedReadOnlyWalkthroughTest(unittest.TestCase):
    def setUp(self) -> None:
        self.seen_auth_headers: list[str | None] = []
        seen = self.seen_auth_headers

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                seen.append(self.headers.get("Authorization"))
                routes = {
                    "/api/v1/health": (200, {"status": "ok"}),
                    "/api/v1/ready": (200, {"status": "ready"}),
                    "/api/v1/actors/me": (
                        200,
                        {"actor_profile_id": "01900000-0000-7000-8000-0000000000aa", "actor_kind": "human"},
                    ),
                    "/api/v1/actors/me/projects": (200, {"items": [{"id": "p1"}]}),
                    "/api/v1/actors/me/assignments": (200, {"items": []}),
                    "/api/v1/actors/me/contributions": (200, {"items": []}),
                    "/api/v1/finance/me/earnings": (
                        200,
                        {
                            "currency": "NGN",
                            "accrued_pending_kobo": 50000,
                            "in_flight_kobo": 0,
                            "paid_kobo": 150000,
                            "pending_obligation_count": 1,
                            "in_flight_obligation_count": 0,
                            "paid_obligation_count": 3,
                            "next_payout_cutoff_at": None,
                        },
                    ),
                    "/api/v1/finance/me/bank-accounts": (200, {"items": []}),
                    "/api/v1/operations/review-lifecycle": (200, {"phase": "live", "generation": 2}),
                    "/api/v1/operations/external-checker-registry/runner-images": (
                        200,
                        {"images": [{"image_digest": "sha256:" + "1" * 64}]},
                    ),
                }
                status, payload = routes.get(self.path, (404, {"error": {"code": "not_found"}}))
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def test_hosted_read_only_authenticated_and_never_prints_token(self) -> None:
        secret_token = "demo-secret-bearer-token-never-echo"
        buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"WORKSTREAM_TOKEN": secret_token}, clear=False),
            mock.patch("sys.stdout", buf),
        ):
            rc = demo_sandbox.main(
                ["hosted-walkthrough", "--read-only", "--api-url", self.base_url, "--json"]
            )
        self.assertEqual(rc, 0)
        output = buf.getvalue()
        self.assertNotIn(secret_token, output)
        parsed = json.loads(output)
        self.assertTrue(parsed["authenticated"])
        self.assertEqual(parsed["surfaces"]["projects"]["item_count"], 1)
        self.assertEqual(parsed["surfaces"]["finance_earnings"]["currency"], "NGN")
        self.assertEqual(parsed["surfaces"]["finance_earnings"]["pending_obligation_count"], 1)
        self.assertEqual(parsed["surfaces"]["finance_earnings"]["paid_kobo"], 150000)
        self.assertEqual(parsed["surfaces"]["operator_review_lifecycle"]["phase"], "live")
        self.assertEqual(parsed["surfaces"]["operator_runner_images"]["image_count"], 1)
        self.assertIn(f"Bearer {secret_token}", self.seen_auth_headers)

    def test_hosted_read_only_unauthenticated_still_verifies_health_and_ready(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "WORKSTREAM_TOKEN"}
        with mock.patch.dict(os.environ, env, clear=True):
            report = demo_sandbox.run_hosted_read_only(self.base_url, None)
        self.assertFalse(report["authenticated"])
        self.assertEqual(report["health"]["status"], "ok")
        self.assertEqual(report["ready"]["status"], "ready")


class ReviewLifecycleTransitionTest(unittest.TestCase):
    def test_ensure_review_lifecycle_transitions_disabled_shadow_live(self) -> None:
        state = {"phase": "disabled", "generation": 1}
        seen_transitions: list[tuple[str, str, int]] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                raw = json.dumps(state).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                seen_transitions.append(
                    (body["current_phase"], body["target_phase"], body["expected_generation"])
                )
                state["phase"] = body["target_phase"]
                state["generation"] += 1
                raw = json.dumps(state).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = demo_sandbox.ApiClient(f"http://127.0.0.1:{server.server_port}", "op-tok")
            result = demo_sandbox._ensure_review_lifecycle_live(client)
            self.assertEqual(result["phase"], "live")
            self.assertEqual(
                seen_transitions,
                [("disabled", "shadow", 1), ("shadow", "live", 2)],
            )
            result2 = demo_sandbox._ensure_review_lifecycle_live(client)
            self.assertEqual(result2["phase"], "live")
            self.assertEqual(len(seen_transitions), 2)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
