#!/usr/bin/env python3
"""Self-service Workstream v0.1 demo sandbox and end-to-end walkthrough runner.

Supports two independent evaluation modes using only the Python 3.10+ standard
library (no host virtualenv or pip installs required):

1. Local Docker sandbox (``up`` -> ``walkthrough`` -> ``down``):
   Starts an isolated local Workstream Compose stack (PostgreSQL, Redis, MinIO,
   FastAPI backend, Celery workers, loopback OCI registry, and the Rust
   external checker service in ``docker-dev`` mode), builds and registers the
   deterministic ``examples/incident_summary`` PRE/POST checker image (zero
   LLM/OpenRouter key needed), bootstraps the local trust root, provisions
   required service identities, transitions the review lifecycle to ``live``,
   and mints local HS256 demo tokens for all six personas under ``.demo/tokens/``.

2. Hosted evaluation (``hosted-walkthrough``):
   Evaluates any deployed HTTPS Workstream API (such as
   ``https://workstream.flowresearch.tech``) using standard Flow Identity bearer
   tokens. Defaults to ``--read-only`` so any single authenticated user can
   verify the deployment safely; ``--full`` runs an isolated multi-actor project
   walkthrough when role tokens and registered checker entries are supplied.

Security notes:
- Secrets and bearer tokens are never printed to stdout or stderr.
- Generated local state under ``.demo/`` uses mode ``0700`` (directories) and
  ``0600`` (files) and is ignored by Git.
- Bearer tokens are sent only to ``https://`` origins or loopback ``http://``
  origins (``127.0.0.1``, ``localhost``, ``[::1]``) with no embedded credentials.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import UUID, uuid4, uuid5
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
INCIDENT_EXAMPLE_DIR = REPO_ROOT / "examples" / "incident_summary"
DEFAULT_STATE_DIR = REPO_ROOT / ".demo"
DEFAULT_HOSTED_URL = "https://workstream.flowresearch.tech"

MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
KEY_NAMESPACE = UUID("8b76c2a0-4f83-4b67-9c12-1e8b3f5a9d22")

DEMO_PERSONAS: tuple[tuple[str, str, str | None], ...] = (
    ("admin", "demo-access-admin", None),
    ("operator", "demo-operator", "operator"),
    ("manager", "demo-manager", "project_manager"),
    ("submitter", "demo-submitter", None),
    ("reviewer", "demo-reviewer", None),
    ("finance", "demo-finance", "finance_authority"),
)

PRE_REQUIREMENT_ID = "terminal.pre.incident_summary_layout"
POST_REQUIREMENT_ID = "terminal.post.incident_summary_counts"
CHECKER_CAPABILITY_ID = "terminal.incident_summary"
CHECKER_CAPABILITY_VERSION = "v1"


class DemoError(RuntimeError):
    """Actionable error raised during demo provisioning or walkthrough."""


def safe_api_url(value: str) -> bool:
    """Allow bearer tokens only over HTTPS or loopback HTTP with no embedded credentials."""
    parts = urlsplit(value)
    if not parts.hostname or parts.username or parts.password:
        return False
    if parts.scheme == "https":
        return True
    if parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS:
        return True
    return False


def require_safe_api_url(value: str) -> str:
    """Normalize and validate an API base URL before transmitting any token."""
    cleaned = value.strip().rstrip("/")
    if not safe_api_url(cleaned):
        raise DemoError(
            "Refusing unsafe API URL. Use https:// for hosted deployments or "
            "http://127.0.0.1 / http://localhost for local sandboxes (with no embedded credentials)."
        )
    return cleaned


def ensure_private_dir(path: Path) -> None:
    """Create a directory with strict owner-only permissions (0700)."""
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def write_private_text(path: Path, content: str) -> None:
    """Atomically create/overwrite a file with owner-only permissions (0600)."""
    ensure_private_dir(path.parent)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def canonical_json_hash(value: object) -> str:
    """Return canonical sha256 digest matching Workstream schema hashing."""
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def stable_idempotency_key(*parts: str) -> str:
    """Return a deterministic UUIDv5 Idempotency-Key for safe reruns."""
    return str(uuid5(KEY_NAMESPACE, "\n".join(parts)))


def parse_env_file(path: Path) -> dict[str, str]:
    """Read a simple KEY=VALUE or export KEY=VALUE file without executing shell code."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        values[key] = val
    return values


def detect_docker_socket_gid() -> int:
    """Return the host /var/run/docker.sock GID on Linux, or 0 for Docker Desktop."""
    sock = Path("/var/run/docker.sock")
    try:
        return sock.stat().st_gid
    except OSError:
        return 0


def generate_demo_env(
    *,
    state_dir: Path,
    project_name: str,
    api_port: int,
    postgres_port: int,
    redis_port: int,
    minio_api_port: int,
    minio_console_port: int,
    registry_port: int,
    existing: dict[str, str] | None = None,
) -> dict[str, str]:
    """Generate an isolated local demo env dictionary with fresh random secrets."""
    prev = existing or {}
    pg_password = prev.get("WORKSTREAM_POSTGRES_PASSWORD") or secrets.token_urlsafe(24)
    minio_user = prev.get("WORKSTREAM_MINIO_ROOT_USER") or f"wsdemo{secrets.token_hex(6)}"
    minio_password = prev.get("WORKSTREAM_MINIO_ROOT_PASSWORD") or secrets.token_urlsafe(24)
    hmac_secret = prev.get("WORKSTREAM_FLOW_AUTH_LOCAL_HMAC_SECRET") or secrets.token_urlsafe(36)
    rate_secret = prev.get("WORKSTREAM_API_RATE_LIMIT_KEY_SECRET") or base64.b64encode(
        secrets.token_bytes(32)
    ).decode("ascii")
    cursor_secret = prev.get("WORKSTREAM_PAGINATION_CURSOR_HMAC_SECRET") or base64.b64encode(
        secrets.token_bytes(32)
    ).decode("ascii")
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    docker_gid = detect_docker_socket_gid()

    try:
        checker_config_rel = "./" + str(
            (state_dir / "checker-service.json").resolve().relative_to(REPO_ROOT.resolve())
        )
    except ValueError:
        checker_config_rel = str((state_dir / "checker-service.json").resolve())

    return {
        "COMPOSE_PROJECT_NAME": project_name,
        "COMPOSE_FILE": "docker-compose.yml:docker-compose.agent-loop.yml",
        "COMPOSE_PROFILES": "backend,agent-loop",
        "LOCAL_UID": str(uid),
        "LOCAL_GID": str(gid),
        "WORKSTREAM_DOCKER_SOCKET_GID": str(docker_gid),
        "WORKSTREAM_API_HOST_PORT": str(api_port),
        "WORKSTREAM_POSTGRES_HOST_PORT": str(postgres_port),
        "WORKSTREAM_REDIS_HOST_PORT": str(redis_port),
        "WORKSTREAM_MINIO_API_HOST_PORT": str(minio_api_port),
        "WORKSTREAM_MINIO_CONSOLE_HOST_PORT": str(minio_console_port),
        "WORKSTREAM_CHECKER_REGISTRY_HOST_PORT": str(registry_port),
        "WORKSTREAM_CHECKER_CONFIG_FILE": checker_config_rel,
        "WORKSTREAM_POSTGRES_PASSWORD": pg_password,
        "WORKSTREAM_DATABASE_URL": (
            f"postgresql+asyncpg://workstream:{pg_password}@postgres:5432/workstream"
        ),
        "WORKSTREAM_MINIO_ROOT_USER": minio_user,
        "WORKSTREAM_MINIO_ROOT_PASSWORD": minio_password,
        "WORKSTREAM_ARTIFACT_S3_BUCKET": "workstream-demo",
        "WORKSTREAM_TOKEN_ISSUER": "https://flow.local/demo",
        "WORKSTREAM_TOKEN_AUDIENCE": "workstream-local-demo",
        "WORKSTREAM_FLOW_AUTH_LOCAL_HMAC_SECRET": hmac_secret,
        "WORKSTREAM_API_RATE_LIMIT_KEY_SECRET": rate_secret,
        "WORKSTREAM_PAGINATION_CURSOR_HMAC_SECRET": cursor_secret,
        "WORKSTREAM_CELERY_WORKER_CONCURRENCY": "2",
    }


def render_env_file(values: dict[str, str]) -> str:
    """Serialize env key-value pairs deterministically."""
    lines = ["# Generated by scripts/demo_sandbox.py — do not commit this file."]
    for key, val in values.items():
        lines.append(f"{key}={val}")
    return "\n".join(lines) + "\n"


def render_persona_token_env(api_url: str, token: str, actor_profile_id: str, role: str) -> str:
    """Serialize one persona's shell-sourceable environment file."""
    return "\n".join(
        [
            f"# Local Workstream demo persona: {role} (generated by scripts/demo_sandbox.py)",
            f"export WORKSTREAM_API_URL={shlex.quote(api_url)}",
            f"export WORKSTREAM_TOKEN={shlex.quote(token)}",
            f"export WORKSTREAM_ACTOR_PROFILE_ID={shlex.quote(actor_profile_id)}",
            "",
        ]
    )


def build_incident_registry_spec(phase: str, image_digest: str) -> dict[str, Any]:
    """Build the ExternalCheckerRegistrySpec for examples/incident_summary (PRE or POST)."""
    if phase == "pre":
        stage, check, req_id = "pre_submit", "incident_summary_layout", PRE_REQUIREMENT_ID
    elif phase == "post":
        stage, check, req_id = "post_submit", "incident_summary_counts", POST_REQUIREMENT_ID
    else:
        raise ValueError(f"unsupported phase: {phase}")
    if re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest) is None:
        raise ValueError("image_digest must be a canonical sha256:<64-hex> digest")

    def _schema(schema_id: str, document: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema_id": schema_id,
            "schema_version": "v1",
            "document": document,
            "schema_sha256": canonical_json_hash(document),
        }

    return {
        "capability_id": CHECKER_CAPABILITY_ID,
        "capability_version": CHECKER_CAPABILITY_VERSION,
        "phase": stage,
        "image_digest": image_digest,
        "configuration_schema": _schema(
            "checker.configuration",
            {
                "type": "object",
                "properties": {"check": {"const": check}},
                "required": ["check"],
                "additionalProperties": False,
            },
        ),
        "input_schema": _schema(
            f"external_checker_{stage}_input",
            {
                "type": "object",
                "properties": {"requirement_id": {"const": req_id}},
                "required": ["requirement_id"],
            },
        ),
        "output_schema": _schema("external_checker_result", {"type": "object"}),
        "resources": {
            "cpu_millis": 500,
            "memory_bytes": 128 * 1024 * 1024,
            "deadline_ms": 30_000,
            "maximum_output_bytes": 32_768,
        },
    }


def build_checker_service_config(
    image: dict[str, Any],
    *,
    compose_project: str,
    sandbox_uid: int,
    sandbox_gid: int,
) -> dict[str, Any]:
    """Build checker-service.json for docker-compose.agent-loop.yml."""
    return {
        "socket_path": "/run/ws-checker/checker.sock",
        "material_root": f"/var/lib/docker/volumes/{compose_project}-checker-material/_data",
        "docker_binary": "/usr/local/bin/docker",
        "runtime": "runc",
        "isolation_mode": "docker-dev",
        "operating_system": image["operating_system"],
        "architecture": image["architecture"],
        "sandbox_uid": sandbox_uid,
        "sandbox_gid": sandbox_gid,
        "cache": [image],
    }


def build_incident_zip_bytes(kind: str, example_dir: Path = INCIDENT_EXAMPLE_DIR) -> bytes:
    """Build deterministic incident_summary submission ZIP bytes in memory."""
    if kind not in {"correct", "incorrect", "pre-missing"}:
        raise ValueError(f"unsupported zip kind: {kind}")
    files = {"events.jsonl": example_dir / "events.jsonl"}
    if kind != "pre-missing":
        files["summary.json"] = example_dir / "fixtures" / kind / "summary.json"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, path in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, path.read_bytes())
    return buffer.getvalue()


def build_manager_authored_rules(guide_md_bytes: bytes) -> bytes:
    """Build deterministic workstream.project_guide_rules.v1 JSON citing guide.md."""
    guide_sha256 = "sha256:" + hashlib.sha256(guide_md_bytes).hexdigest()
    pre_spec = {
        "evaluation_method": "Inspect the candidate ZIP archive before Submission creation.",
        "inputs": [
            {
                "input_id": "candidate_package",
                "kind": "package",
                "purpose": "Candidate ZIP package to inspect before Submission creation.",
            }
        ],
        "check_steps": [
            "Verify events.jsonl and summary.json exist at the ZIP root.",
            "Verify summary.json is valid UTF-8 JSON with expected top-level fields.",
        ],
        "pass_conditions": ["Both events.jsonl and valid summary.json are present at root."],
        "failure_findings": [
            {
                "code": "summary_missing",
                "level": "error",
                "condition": "summary.json is absent from the ZIP root.",
                "message": "The candidate ZIP package is missing summary.json.",
            }
        ],
        "positive_tests": ["A ZIP with events.jsonl and valid summary.json passes PRE."],
        "negative_tests": [
            {
                "name": "missing_summary_json",
                "scenario": "Candidate ZIP omits summary.json.",
                "expected_verdict": "failed",
                "expected_finding_codes": ["summary_missing"],
            }
        ],
        "implementation_needs": ["Read the candidate ZIP root entries and parse summary.json."],
        "inability_to_evaluate": [
            {
                "code": "invalid_output",
                "condition": "The candidate ZIP package cannot be read.",
            }
        ],
    }
    post_spec = {
        "evaluation_method": "Evaluate exact per-service incident counts in summary.json.",
        "inputs": [
            {
                "input_id": "submitted_package",
                "kind": "package",
                "purpose": "Immutable submitted ZIP package to evaluate.",
            }
        ],
        "check_steps": [
            "Verify events.jsonl matches the fixed incident event log.",
            "Recompute per-service total and error counts and compare to summary.json.",
        ],
        "pass_conditions": ["Every per-service total and error count matches events.jsonl."],
        "failure_findings": [
            {
                "code": "count_mismatch",
                "level": "error",
                "condition": "One or more computed counts do not match summary.json.",
                "message": "The reported incident counts do not match events.jsonl.",
            }
        ],
        "positive_tests": ["A ZIP with exact per-service counts passes POST."],
        "negative_tests": [
            {
                "name": "wrong_service_counts",
                "scenario": "summary.json reports an incorrect count for a service.",
                "expected_verdict": "failed",
                "expected_finding_codes": ["count_mismatch"],
            }
        ],
        "implementation_needs": ["Read events.jsonl and summary.json from /work/input."],
        "inability_to_evaluate": [
            {
                "code": "invalid_output",
                "condition": "The submitted package cannot be read.",
            }
        ],
    }
    payload = {
        "format": "workstream.project_guide_rules.v1",
        "status": "draft_ready",
        "findings": [
            {
                "severity": "info",
                "code": "guide.ready",
                "message": "Incident summary guide rules are complete for deterministic evaluation.",
                "evidence_refs": [{"document": guide_sha256, "section": "Submission format"}],
            }
        ],
        "submission_artifact_policy": {
            "maximum_file_size_bytes": 1_048_576,
            "maximum_package_size_bytes": 4_194_304,
            "required_artifacts": ["events.jsonl", "summary.json"],
        },
        "requirements": [
            {
                "suggestion_id": PRE_REQUIREMENT_ID,
                "statement": "Candidate ZIP must include root events.jsonl and well-formed summary.json.",
                "stage": "pre_submit",
                "classification_rationale": "File presence and JSON shape are verified before Submission creation.",
                "check_specification": pre_spec,
                "evidence_refs": [{"document": guide_sha256, "section": "Submission format"}],
            },
            {
                "suggestion_id": POST_REQUIREMENT_ID,
                "statement": "Submitted summary.json must contain exact per-service totals and error counts.",
                "stage": "post_submit",
                "classification_rationale": "Exact count verification runs asynchronously on the immutable Submission.",
                "check_specification": post_spec,
                "evidence_refs": [{"document": guide_sha256, "section": "Evaluation rules"}],
            },
        ],
        "setup_notes": ["Deterministic manager-authored demo guide (no model inference required)."],
    }
    return json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")


def encode_multipart_submission(
    zip_bytes: bytes,
    finding_responses: list[dict[str, str]],
) -> tuple[str, bytes]:
    """Build a multipart/form-data body with bundle ZIP and finding_responses JSON."""
    boundary = f"wsdemo-{secrets.token_hex(16)}"
    parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="bundle"; filename="submission.zip"\r\n'
            f"Content-Type: application/zip\r\n\r\n"
        ).encode("utf-8")
        + zip_bytes
        + b"\r\n",
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="finding_responses"\r\n'
            f"Content-Type: application/json\r\n\r\n"
            f"{json.dumps(finding_responses)}\r\n"
        ).encode("utf-8"),
        f"--{boundary}--\r\n".encode("utf-8"),
    ]
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


class ApiClient:
    """Minimal stdlib HTTP JSON/binary client with strict URL safety checks."""

    def __init__(self, base_url: str, token: str | None = None, *, timeout: int = 60) -> None:
        self.base_url = require_safe_api_url(base_url)
        self._token = token
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | None = None,
    ) -> tuple[int, Any, dict[str, str]]:
        url = self.base_url + path
        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                url = f"{url}?{urlencode(filtered)}"
        req_headers: dict[str, str] = {"Accept": "application/json"}
        if self._token:
            req_headers["Authorization"] = f"Bearer {self._token}"
        if headers:
            req_headers.update(headers)

        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif raw_body is not None:
            data = raw_body
            if content_type:
                req_headers["Content-Type"] = content_type

        req = Request(url, data=data, headers=req_headers, method=method.upper())
        try:
            with urlopen(req, timeout=timeout or self.timeout) as resp:
                resp_bytes = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, _decode_response_body(resp_bytes, resp_headers), resp_headers
        except HTTPError as err:
            err_bytes = err.read()
            err_headers = {k.lower(): v for k, v in err.headers.items()}
            return err.code, _decode_response_body(err_bytes, err_headers), err_headers
        except URLError as err:
            raise DemoError(f"HTTP request failed ({method} {path}): {err.reason}") from None


def _decode_response_body(raw: bytes, headers: dict[str, str]) -> Any:
    if not raw:
        return None
    ctype = headers.get("content-type", "")
    if "json" in ctype or raw.lstrip().startswith((b"{", b"[")):
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return raw.decode("utf-8", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _expect_status(
    status: int,
    body: Any,
    expected: int | tuple[int, ...],
    context: str,
) -> Any:
    allowed = (expected,) if isinstance(expected, int) else expected
    if status not in allowed:
        err_code = body.get("error", {}).get("code") if isinstance(body, dict) else None
        err_msg = body.get("error", {}).get("message") if isinstance(body, dict) else None
        detail = f" code={err_code} message={err_msg}" if err_code else f" body={str(body)[:300]}"
        raise DemoError(f"{context} failed: expected HTTP {allowed}, got {status}.{detail}")
    return body


def _compose_cmd(env_file: Path, *args: str, profiles: tuple[str, ...] = ()) -> list[str]:
    cmd = [
        "docker",
        "compose",
        "--env-file",
        str(env_file),
        "-f",
        str(REPO_ROOT / "docker-compose.yml"),
        "-f",
        str(REPO_ROOT / "docker-compose.agent-loop.yml"),
    ]
    for profile in profiles:
        cmd.extend(["--profile", profile])
    cmd.extend(args)
    return cmd


def _run(cmd: list[str], *, capture: bool = False, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        check=check,
        capture_output=capture,
        text=True,
    )


def publish_incident_checker_image(registry: str, repository: str = "incident-summary") -> dict[str, Any]:
    """Build, push, and pull examples/incident_summary by exact platform manifest digest."""
    if re.fullmatch(r"(localhost|127\.0\.0\.1):[0-9]{1,5}", registry) is None:
        raise DemoError("Demo checker image publishes only to a loopback registry.")
    tagged = f"{registry}/{repository}:local"
    _run(
        [
            "docker",
            "build",
            "--provenance=false",
            "--sbom=false",
            "--tag",
            tagged,
            str(INCIDENT_EXAMPLE_DIR),
        ]
    )
    _run(["docker", "push", tagged])
    req = Request(
        f"http://{registry}/v2/{repository}/manifests/local",
        method="HEAD",
        headers={"Accept": ",".join(MANIFEST_TYPES)},
    )
    with urlopen(req, timeout=15) as resp:
        media_type = resp.headers["Content-Type"]
        byte_count = int(resp.headers["Content-Length"])
        digest = resp.headers["Docker-Content-Digest"]
    if media_type not in MANIFEST_TYPES:
        raise DemoError(f"Local registry returned {media_type}, expected a single-platform manifest.")
    reference = f"{registry}/{repository}@{digest}"
    _run(["docker", "pull", "--quiet", reference])
    inspected_raw = _run(
        ["docker", "image", "inspect", "--format", "{{json .}}", reference], capture=True
    ).stdout
    inspected = json.loads(inspected_raw)
    if reference not in inspected.get("RepoDigests", []):
        raise DemoError("Docker daemon did not record the platform-manifest RepoDigest.")
    return {
        "repository": f"{registry}/{repository}",
        "platform_manifest_digest": digest,
        "platform_manifest_media_type": media_type,
        "platform_manifest_byte_count": byte_count,
        "operating_system": inspected["Os"],
        "architecture": inspected["Architecture"],
        "config_image_id": inspected["Id"],
    }


def wait_for_ready(api_url: str, *, timeout_seconds: int = 120) -> dict[str, Any]:
    """Poll GET /api/v1/ready until the API reports ready."""
    client = ApiClient(api_url, timeout=10)
    deadline = time.monotonic() + timeout_seconds
    last_error = "no response yet"
    while time.monotonic() < deadline:
        try:
            status, body, _ = client.request("GET", "/api/v1/ready")
            if status == 200 and isinstance(body, dict) and body.get("status") == "ready":
                return body
            last_error = f"HTTP {status}: {body}"
        except DemoError as exc:
            last_error = str(exc)
        time.sleep(2)
    raise DemoError(f"Workstream API did not become ready within {timeout_seconds}s ({last_error}).")


def _issue_local_token(env_file: Path, subject: str, *, lifetime_seconds: int = 28_800) -> str:
    proc = _run(
        _compose_cmd(
            env_file,
            "exec",
            "-T",
            "backend",
            "python",
            "scripts/issue_local_flow_token.py",
            "--subject",
            subject,
            "--lifetime-seconds",
            str(lifetime_seconds),
        ),
        capture=True,
    )
    token = proc.stdout.strip()
    if not token:
        raise DemoError(f"Failed to mint local demo token for subject {subject}.")
    return token


def _ensure_review_lifecycle_live(operator_client: ApiClient) -> dict[str, Any]:
    """Transition the joint review lifecycle to live through the public Operator API."""
    status, body, _ = operator_client.request("GET", "/api/v1/operations/review-lifecycle")
    state = _expect_status(status, body, 200, "read review lifecycle")
    phase = state["phase"]
    generation = state["generation"]
    if phase == "live":
        return state
    transitions = {"disabled": ["shadow", "live"], "shadow": ["live"]}
    steps = transitions.get(phase)
    if steps is None:
        raise DemoError(f"Cannot automatically transition review lifecycle from phase={phase!r}.")
    for target in steps:
        st, resp, _ = operator_client.request(
            "POST",
            "/api/v1/operations/review-lifecycle/transition",
            headers={"Idempotency-Key": stable_idempotency_key("lifecycle", phase, target, str(generation))},
            json_body={
                "expected_generation": generation,
                "current_phase": phase,
                "target_phase": target,
                "reason": "Enable live acceptance lifecycle for local Workstream demo sandbox",
            },
        )
        updated = _expect_status(st, resp, (200, 201), f"transition review lifecycle {phase}->{target}")
        phase = updated["phase"]
        generation = updated["generation"]
        state = updated
    return state


def _register_checker(
    operator_client: ApiClient,
    spec: dict[str, Any],
    *,
    key_salt: str,
) -> dict[str, Any]:
    """Register one external checker spec idempotently and return entry id & digest."""
    key = stable_idempotency_key("register-checker", key_salt, spec["phase"], spec["image_digest"])
    st, body, _ = operator_client.request(
        "POST",
        "/api/v1/operations/external-checker-registry",
        headers={"Idempotency-Key": key},
        json_body=spec,
    )
    if st in (200, 201):
        return {
            "registry_entry_id": body["registry_entry_id"],
            "registry_entry_digest": body["registry_entry_digest"],
        }
    raise DemoError(
        f"Registering {spec['phase']} checker failed with HTTP {st}: {body}"
    )


def cmd_up(args: argparse.Namespace) -> int:
    """Bring up the isolated local Docker demo sandbox and mint all persona tokens."""
    state_dir = Path(args.state_dir).resolve()
    ensure_private_dir(state_dir)
    ensure_private_dir(state_dir / "tokens")

    if shutil.which("docker") is None:
        raise DemoError("Docker CLI not found on PATH. Install Docker Engine / Docker Desktop first.")
    docker_root = _run(["docker", "info", "--format", "{{.DockerRootDir}}"], capture=True).stdout.strip()
    if docker_root != "/var/lib/docker":
        print(
            f"WARNING: DockerRootDir is {docker_root!r} (expected '/var/lib/docker'). "
            "docker-compose.agent-loop.yml assumes /var/lib/docker for checker material bind mounts.",
            file=sys.stderr,
        )

    env_file = state_dir / "demo.env"
    existing_env = parse_env_file(env_file)
    env_values = generate_demo_env(
        state_dir=state_dir,
        project_name=existing_env.get("COMPOSE_PROJECT_NAME", args.project_name),
        api_port=int(existing_env.get("WORKSTREAM_API_HOST_PORT", args.api_port)),
        postgres_port=int(existing_env.get("WORKSTREAM_POSTGRES_HOST_PORT", args.postgres_port)),
        redis_port=int(existing_env.get("WORKSTREAM_REDIS_HOST_PORT", args.redis_port)),
        minio_api_port=int(existing_env.get("WORKSTREAM_MINIO_API_HOST_PORT", args.minio_api_port)),
        minio_console_port=int(
            existing_env.get("WORKSTREAM_MINIO_CONSOLE_HOST_PORT", args.minio_console_port)
        ),
        registry_port=int(existing_env.get("WORKSTREAM_CHECKER_REGISTRY_HOST_PORT", args.registry_port)),
        existing=existing_env,
    )
    write_private_text(env_file, render_env_file(env_values))

    api_url = f"http://127.0.0.1:{env_values['WORKSTREAM_API_HOST_PORT']}"
    registry_addr = f"localhost:{env_values['WORKSTREAM_CHECKER_REGISTRY_HOST_PORT']}"

    print("[1/7] Starting PostgreSQL, Redis, MinIO, backend API, and Celery workers...")
    up_profiles = ("backend", "finance") if args.with_finance else ("backend",)
    up_args = ["up", "--wait"]
    if not args.skip_build:
        up_args.insert(1, "--build")
    _run(_compose_cmd(env_file, *up_args, profiles=up_profiles))

    print("[2/7] Starting loopback OCI registry and building examples/incident_summary checker...")
    _run(_compose_cmd(env_file, "up", "--wait", "checker-registry", profiles=("backend", "agent-loop")))
    image = publish_incident_checker_image(registry_addr)

    checker_cfg = build_checker_service_config(
        image,
        compose_project=env_values["COMPOSE_PROJECT_NAME"],
        sandbox_uid=int(env_values["LOCAL_UID"]),
        sandbox_gid=int(env_values["LOCAL_GID"]),
    )
    pre_spec = build_incident_registry_spec("pre", image["platform_manifest_digest"])
    post_spec = build_incident_registry_spec("post", image["platform_manifest_digest"])
    write_private_text(state_dir / "checker-service.json", json.dumps(checker_cfg, indent=2) + "\n")
    write_private_text(state_dir / "registry-pre.json", json.dumps(pre_spec, indent=2) + "\n")
    write_private_text(state_dir / "registry-post.json", json.dumps(post_spec, indent=2) + "\n")

    print("[3/7] Starting isolated Rust external checker service...")
    checker_up = ["up", "--wait", "checker"]
    if not args.skip_build:
        checker_up.insert(1, "--build")
    _run(_compose_cmd(env_file, *checker_up, profiles=("backend", "agent-loop")))

    print("[4/7] Waiting for API readiness...")
    wait_for_ready(api_url)

    print("[5/7] Minting local persona tokens and bootstrapping trust root...")
    persona_tokens: dict[str, str] = {}
    persona_ids: dict[str, str] = {}
    for role, subject, _system_role in DEMO_PERSONAS:
        token = _issue_local_token(env_file, subject)
        me_status, me_body, _ = ApiClient(api_url, token).request("GET", "/api/v1/actors/me")
        me = _expect_status(me_status, me_body, 200, f"whoami for {role}")
        actor_id = me["actor_profile_id"]
        persona_tokens[role] = token
        persona_ids[role] = actor_id
        write_private_text(
            state_dir / "tokens" / f"{role}.env",
            render_persona_token_env(api_url, token, actor_id, role),
        )

    boot = _run(
        _compose_cmd(
            env_file,
            "exec",
            "-T",
            "backend",
            "python",
            "scripts/bootstrap_access_administrator.py",
            "--actor-profile-id",
            persona_ids["admin"],
            "--execute",
        ),
        capture=True,
        check=False,
    )
    if boot.returncode not in (0, 3):
        raise DemoError(f"Access Administrator bootstrap failed (exit {boot.returncode}): {boot.stdout}")

    admin_client = ApiClient(api_url, persona_tokens["admin"])
    for role, _subject, system_role in DEMO_PERSONAS:
        if not system_role:
            continue
        st, body, _ = admin_client.request(
            "POST",
            "/api/v1/admin-role-grants",
            headers={"Idempotency-Key": stable_idempotency_key("admin-grant", persona_ids[role], system_role)},
            json_body={
                "target_actor_profile_id": persona_ids[role],
                "role": system_role,
                "scope_type": "system",
                "reason": "Self-service local Workstream demo sandbox",
            },
        )
        if st not in (200, 201, 409):
            raise DemoError(f"Granting system role {system_role} failed (HTTP {st}): {body}")

    print("[6/7] Provisioning required internal service identities...")
    _run(
        _compose_cmd(
            env_file,
            "exec",
            "-T",
            "backend",
            "python",
            "scripts/provision_local_service_actors.py",
            "--admin-subject",
            "demo-access-admin",
        ),
        capture=True,
    )

    print("[7/7] Enabling live review lifecycle and registering PRE/POST demo checkers...")
    operator_client = ApiClient(api_url, persona_tokens["operator"])
    lifecycle = _ensure_review_lifecycle_live(operator_client)
    pre_entry = _register_checker(operator_client, pre_spec, key_salt=env_values["COMPOSE_PROJECT_NAME"])
    post_entry = _register_checker(operator_client, post_spec, key_salt=env_values["COMPOSE_PROJECT_NAME"])

    state = {
        "api_url": api_url,
        "compose_project": env_values["COMPOSE_PROJECT_NAME"],
        "personas": {role: {"actor_profile_id": persona_ids[role]} for role, _, _ in DEMO_PERSONAS},
        "review_lifecycle_phase": lifecycle["phase"],
        "checker_image_digest": image["platform_manifest_digest"],
        "pre_checker": pre_entry,
        "post_checker": post_entry,
    }
    write_private_text(state_dir / "state.json", json.dumps(state, indent=2) + "\n")

    print("\nWorkstream local demo sandbox is READY.")
    print(f"  API URL:          {api_url}")
    print(f"  Review lifecycle: {lifecycle['phase']}")
    print(f"  PRE checker:      {pre_entry['registry_entry_id']}")
    print(f"  POST checker:     {post_entry['registry_entry_id']}")
    print(f"  Persona env dir:  {state_dir / 'tokens'} (mode 0600, tokens never printed)")
    print("\nNext steps:")
    print("  1. Run the full automated end-to-end walkthrough:")
    print("       python3 scripts/demo_sandbox.py walkthrough")
    print("  2. Or explore interactively with the Workstream CLI:")
    print(f"       source {state_dir / 'tokens' / 'manager.env'} && workstream whoami")
    print("  3. Stop and clean up when finished:")
    print("       python3 scripts/demo_sandbox.py down --volumes --purge")
    return 0


def _poll_until(
    description: str,
    check_fn: Any,
    *,
    timeout_seconds: int = 180,
    interval_seconds: float = 2.0,
) -> Any:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        result = check_fn()
        if result is not None:
            return result
        time.sleep(interval_seconds)
    raise DemoError(f"Timed out waiting for {description} after {timeout_seconds}s.")


def _setup_demo_project(
    *,
    manager: ApiClient,
    finance: ApiClient,
    submitter_id: str,
    reviewer_id: str | None,
    pre_checker: dict[str, str],
    post_checker: dict[str, str],
    human_review_required: bool,
    slug_prefix: str,
) -> dict[str, str]:
    """Create, configure, approve, and activate one deterministic demo project."""
    suffix = secrets.token_hex(4)
    slug = f"{slug_prefix}-{suffix}"
    mode_label = "human-review" if human_review_required else "auto-accept"

    st, body, _ = manager.request(
        "POST",
        "/api/v1/projects",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "name": f"Workstream Demo ({mode_label}) {suffix}",
            "slug": slug,
            "description": "Self-service Workstream v0.1 end-to-end demonstration project.",
        },
    )
    project = _expect_status(st, body, 201, "create demo project")
    project_id = project["id"]

    qual = {
        "skills_snapshot": {"terminal": "verified", "json": "verified"},
        "reputation_snapshot": {"demo_tier": "alpha"},
        "prior_project_work_refs": [],
        "external_expertise_refs": [],
    }
    st, body, _ = manager.request(
        "POST",
        f"/api/v1/projects/{project_id}/role-grants",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "target_actor_profile_id": submitter_id,
            "role": "submitter",
            "qualification": qual,
            "reason": "Demo submitter grant",
        },
    )
    _expect_status(st, body, (200, 201), "grant submitter role")

    if reviewer_id:
        st, body, _ = manager.request(
            "POST",
            f"/api/v1/projects/{project_id}/role-grants",
            headers={"Idempotency-Key": str(uuid4())},
            json_body={
                "target_actor_profile_id": reviewer_id,
                "role": "reviewer",
                "qualification": qual,
                "reason": "Demo reviewer grant",
            },
        )
        _expect_status(st, body, (200, 201), "grant reviewer role")

    # Publish an unpaid ContributionPolicy (zero external payout setup needed).
    cp_root = f"/api/v1/projects/{project_id}/contribution-policies"
    st, body, _ = finance.request(
        "POST",
        f"{cp_root}/drafts",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"name": "Demo v0.1 Contribution Policy"},
    )
    cp_draft = _expect_status(st, body, 201, "create contribution policy draft")
    cp_ver_path = (
        f"{cp_root}/{cp_draft['contribution_policy_id']}"
        f"/versions/{cp_draft['contribution_policy_version_id']}"
    )
    st, body, _ = finance.request(
        "PUT",
        cp_ver_path,
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "instrument_type": None,
            "unit_code": None,
            "adapter_binding_id": None,
            "rules": [
                {"contribution_type": "accepted_submission", "compensation_mode": "unpaid"},
                {"contribution_type": "completed_review", "compensation_mode": "unpaid"},
            ],
        },
    )
    _expect_status(st, body, 200, "update contribution policy draft")
    st, body, _ = finance.request(
        "POST",
        f"{cp_ver_path}/publication",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={},
    )
    _expect_status(st, body, 200, "publish contribution policy")

    # Create guide with guide.md + deterministic manager-authored workstream-rules.json.
    guide_md_bytes = (INCIDENT_EXAMPLE_DIR / "guide.md").read_bytes()
    rules_bytes = build_manager_authored_rules(guide_md_bytes)
    guide_req = json.loads((INCIDENT_EXAMPLE_DIR / "guide-request.json").read_text(encoding="utf-8"))
    guide_req["version"] = f"demo-{suffix}"
    guide_req["documents"] = [
        {"label": "guide.md", "media_type": "text/markdown"},
        {"label": "workstream-rules.json", "media_type": "text/markdown"},
    ]
    st, body, _ = manager.request(
        "POST",
        f"/api/v1/projects/{project_id}/guides",
        headers={"Idempotency-Key": str(uuid4())},
        json_body=guide_req,
    )
    created_guide = _expect_status(st, body, 201, "create guide")
    guide_id = created_guide["id"]
    guide_path = f"/api/v1/projects/{project_id}/guides/{guide_id}"

    docs_by_label = {doc["label"]: doc["document_id"] for doc in created_guide["documents"]}
    for label, content_bytes in (("guide.md", guide_md_bytes), ("workstream-rules.json", rules_bytes)):
        st, body, _ = manager.request(
            "POST",
            f"{guide_path}/documents/{docs_by_label[label]}/content",
            headers={"Idempotency-Key": str(uuid4())},
            raw_body=content_bytes,
            content_type="text/markdown",
        )
        _expect_status(st, body, (200, 201, 202), f"upload guide document {label}")

    def _check_docs_ready() -> bool | None:
        s, b, _ = manager.request("GET", f"{guide_path}/setup-runs/latest")
        if s == 200 and isinstance(b, dict) and b.get("documents_ready_at"):
            return True
        return None

    _poll_until("guide document commit", _check_docs_ready)

    # Configure review and revision policies on the draft guide.
    st, body, _ = manager.request(
        "PUT",
        f"{guide_path}/review-policy",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": '"no-current-policy"'},
        json_body={
            "human_review_required": human_review_required,
            "review_preference_window_seconds": 3600,
            "review_lease_duration_seconds": 1800,
            "max_active_review_leases_per_reviewer": 1,
            "self_review_allowed": False,
            "finding_evidence_requirement": "optional",
            "requires_second_review": False,
            "allowed_decisions": ["accept", "needs_revision", "reject"],
            "minimum_finding_fields": [],
        },
    )
    _expect_status(st, body, (200, 201), "set review policy")

    st, body, _ = manager.request(
        "PUT",
        f"{guide_path}/revision-policy",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": '"no-current-policy"'},
        json_body={
            "max_revision_rounds": 3,
            "revision_deadline_hours": 48,
            "allowed_resubmission_states": ["needs_revision"],
            "reviewer_reassignment_rule": None,
        },
    )
    _expect_status(st, body, (200, 201), "set revision policy")

    # Run deterministic manager_authored guide setup (zero LLM calls).
    st, body, _ = manager.request(
        "POST",
        f"{guide_path}/setup",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"mode": "manager_authored"},
    )
    _expect_status(st, body, (200, 202), "start manager_authored guide setup")

    def _check_setup() -> str | None:
        s, b, _ = manager.request("GET", f"{guide_path}/setup-runs/latest")
        if s == 200 and isinstance(b, dict):
            if b.get("finalized_compilation_id"):
                return str(b["finalized_compilation_id"])
            if b.get("status") in {"failed", "compilation_invalid_terminal", "blocked"}:
                raise DemoError(f"Guide setup failed: {b}")
        return None

    compilation_id = _poll_until("guide compilation", _check_setup)
    comp_path = f"{guide_path}/compilations/{compilation_id}"

    st, proposal, _ = manager.request("GET", f"{comp_path}/proposal")
    _expect_status(st, proposal, 200, "read compilation proposal")

    st, pre_approval, _ = manager.request(
        "POST",
        f"{comp_path}/pre-submission-approval",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "target": proposal["target"],
            "acknowledged_warning_hashes": proposal.get("warning_hashes", []),
            "pre_submit_attachments": [
                {
                    "requirement_id": PRE_REQUIREMENT_ID,
                    "registry_entry_id": pre_checker["registry_entry_id"],
                    "registry_entry_digest": pre_checker["registry_entry_digest"],
                    "configuration": {"check": "incident_summary_layout"},
                }
            ],
            "post_submit_attachments": [
                {
                    "requirement_id": POST_REQUIREMENT_ID,
                    "registry_entry_id": post_checker["registry_entry_id"],
                    "registry_entry_digest": post_checker["registry_entry_digest"],
                    "configuration": {"check": "incident_summary_counts"},
                }
            ],
        },
    )
    _expect_status(st, pre_approval, 200, "approve PRE submission policy")

    def _check_post_policy() -> dict[str, Any] | None:
        s, b, _ = manager.request("GET", f"{comp_path}/proposal")
        if s != 200 or not isinstance(b, dict):
            return None
        policy_id = b.get("post_submit_policy_id")
        if not policy_id:
            return None
        ps, pb, _ = manager.request("GET", f"{comp_path}/post-submission-policies/{policy_id}")
        if ps == 200 and isinstance(pb, dict) and pb.get("target"):
            return pb
        return None

    post_pkg = _poll_until("POST policy derivation", _check_post_policy)
    post_policy_id = post_pkg["target"]["policy_id"]
    post_path = f"{comp_path}/post-submission-policies/{post_policy_id}"

    st, body, _ = manager.request(
        "POST",
        f"{post_path}/approval",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"target": post_pkg["target"]},
    )
    _expect_status(st, body, 200, "approve POST submission policy")

    st, ready_post, _ = manager.request("GET", post_path)
    _expect_status(st, ready_post, 200, "read approved POST policy activation context")
    ctx = ready_post["activation_context"]
    st, body, _ = manager.request(
        "POST",
        f"{guide_path}/activate",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "target": ready_post["target"],
            "post_approval_operation_id": ctx["post_approval_operation_id"],
            "post_approval_output_digest": ctx["post_approval_output_digest"],
            "guide_mutation_generation": ctx["guide_mutation_generation"],
            "review": ctx["review"],
            "revision": ctx["revision"],
            "contribution_policy_id": ctx["contribution"]["contribution_policy_id"],
            "contribution_policy_version_id": ctx["contribution"]["contribution_policy_version_id"],
            "expected_previous_active_guide_id": ctx["expected_previous_active_guide_id"],
            "expected_previous_active_guide_generation": ctx["expected_previous_active_guide_generation"],
        },
    )
    _expect_status(st, body, 200, "activate guide")

    return {"project_id": project_id, "guide_id": guide_id, "slug": slug}


def _wait_for_submission_stage(
    submitter: ApiClient,
    task_id: str,
    idempotency_key: str,
    expected_stage: str,
    *,
    timeout_seconds: int = 240,
) -> dict[str, Any]:
    path = f"/api/v1/tasks/{task_id}/submission-operations"

    def _poll() -> dict[str, Any] | None:
        st, body, _ = submitter.request("GET", path, params={"idempotency_key": idempotency_key})
        view = _expect_status(st, body, 200, "poll submission operation")
        if view.get("processing_stage") == expected_stage:
            return view
        if view.get("operationally_stalled") or view.get("processing_stage") not in {
            "finalization_pending",
            "evaluation_pending",
            "evaluation_running",
        }:
            raise DemoError(
                f"Expected submission stage {expected_stage!r}, got "
                f"{view.get('processing_stage')!r} (failure_code={view.get('failure_code')!r})."
            )
        return None

    return _poll_until(f"submission stage {expected_stage}", _poll, timeout_seconds=timeout_seconds)


def _create_and_publish_task(manager: ApiClient, project_id: str, title: str) -> str:
    task_md = (INCIDENT_EXAMPLE_DIR / "task.md").read_text(encoding="utf-8")
    st, body, _ = manager.request(
        "POST",
        f"/api/v1/projects/{project_id}/tasks",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "title": title,
            "description": task_md,
            "task_size": "small",
            "skill_tags": ["operations", "event-summary"],
        },
    )
    task = _expect_status(st, body, 201, "create task")
    task_id = task["id"]
    st, body, _ = manager.request(
        "POST",
        f"/api/v1/projects/{project_id}/tasks/{task_id}/publish",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"reason": "Publish demo task"},
    )
    _expect_status(st, body, 200, "publish task")
    return task_id


def run_auto_accept_branch(
    *,
    manager: ApiClient,
    finance: ApiClient,
    submitter: ApiClient,
    submitter_id: str,
    pre_checker: dict[str, str],
    post_checker: dict[str, str],
) -> dict[str, Any]:
    """Run Branch A: human_review_required=false (skip -> PRE reject -> POST fail -> auto-accept)."""
    proj = _setup_demo_project(
        manager=manager,
        finance=finance,
        submitter_id=submitter_id,
        reviewer_id=None,
        pre_checker=pre_checker,
        post_checker=post_checker,
        human_review_required=False,
        slug_prefix="ws-demo-auto",
    )
    task_id = _create_and_publish_task(
        manager, proj["project_id"], "Demo Task A: Incident summary (auto-accept)"
    )

    # Demonstrate claim -> voluntary skip -> re-claim.
    st, claim1, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/claim",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"reason": "Initial demo claim"},
    )
    _expect_status(st, claim1, (200, 201), "initial claim")
    st, skip_body, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/skip",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"reason": "Demonstrate voluntary skip back to ready"},
    )
    _expect_status(st, skip_body, 200, "voluntary skip")

    st, claim2, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/claim",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"reason": "Re-claim after skip"},
    )
    claim2 = _expect_status(st, claim2, (200, 201), "re-claim task")
    assignment_id = claim2["assignment"]["id"]

    # Step 1: PRE rejection (missing summary.json -> HTTP 422, zero Submission created).
    pre_key = str(uuid4())
    st, pre_err, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/submissions",
        headers={
            "X-Task-Assignment-Id": assignment_id,
            "Idempotency-Key": pre_key,
        },
        raw_body=build_incident_zip_bytes("pre-missing"),
        content_type="application/zip",
    )
    _expect_status(st, pre_err, 422, "PRE missing-file refusal")

    # Step 2: Incorrect summary -> HTTP 202 + isolated POST checker routes to needs_revision (v1).
    v1_key = str(uuid4())
    st, v1_receipt, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/submissions",
        headers={
            "X-Task-Assignment-Id": assignment_id,
            "Idempotency-Key": v1_key,
        },
        raw_body=build_incident_zip_bytes("incorrect"),
        content_type="application/zip",
    )
    _expect_status(st, v1_receipt, 202, "submit incorrect v1")
    v1_outcome = _wait_for_submission_stage(submitter, task_id, v1_key, "needs_revision")

    # Step 3: Correct summary -> HTTP 202 + POST passes -> automatic FinalAcceptance (v2).
    v2_key = str(uuid4())
    st, v2_receipt, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/submissions",
        headers={
            "X-Task-Assignment-Id": assignment_id,
            "Idempotency-Key": v2_key,
        },
        raw_body=build_incident_zip_bytes("correct"),
        content_type="application/zip",
    )
    _expect_status(st, v2_receipt, 202, "submit correct v2")
    v2_outcome = _wait_for_submission_stage(submitter, task_id, v2_key, "accepted")

    st, contribs, _ = submitter.request(
        "GET", "/api/v1/actors/me/contributions", params={"project_id": proj["project_id"]}
    )
    _expect_status(st, contribs, 200, "read submitter contributions")
    matched = [c for c in contribs.get("items", []) if c.get("task_id") == task_id]
    if len(matched) != 1 or matched[0].get("acceptance_source") != "task_post_submit_route":
        raise DemoError(f"Expected 1 automatic ContributionRecord, observed: {matched}")

    return {
        "project_id": proj["project_id"],
        "task_id": task_id,
        "assignment_id": assignment_id,
        "pre_rejected_code": pre_err.get("error", {}).get("code"),
        "v1_submission_id": v1_outcome["submission_id"],
        "v2_submission_id": v2_outcome["submission_id"],
        "contribution_id": matched[0]["contribution_id"],
        "acceptance_source": matched[0]["acceptance_source"],
    }


def run_human_review_branch(
    *,
    manager: ApiClient,
    finance: ApiClient,
    submitter: ApiClient,
    reviewer: ApiClient,
    submitter_id: str,
    reviewer_id: str,
    pre_checker: dict[str, str],
    post_checker: dict[str, str],
) -> dict[str, Any]:
    """Run Branch B: human_review_required=true (needs_revision -> finding_responses -> accept)."""
    proj = _setup_demo_project(
        manager=manager,
        finance=finance,
        submitter_id=submitter_id,
        reviewer_id=reviewer_id,
        pre_checker=pre_checker,
        post_checker=post_checker,
        human_review_required=True,
        slug_prefix="ws-demo-human",
    )
    task_id = _create_and_publish_task(
        manager, proj["project_id"], "Demo Task B: Incident summary (human-reviewed)"
    )

    st, claim, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/claim",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={"reason": "Claim human-reviewed demo task"},
    )
    claim = _expect_status(st, claim, (200, 201), "claim human-review task")
    assignment_id = claim["assignment"]["id"]

    # Round 1 submission -> PRE + POST pass -> review_pending.
    v1_key = str(uuid4())
    st, v1_receipt, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/submissions",
        headers={
            "X-Task-Assignment-Id": assignment_id,
            "Idempotency-Key": v1_key,
        },
        raw_body=build_incident_zip_bytes("correct"),
        content_type="application/zip",
    )
    _expect_status(st, v1_receipt, 202, "submit human-review v1")
    v1_outcome = _wait_for_submission_stage(submitter, task_id, v1_key, "review_pending")

    def _claim_review_lease() -> str:
        def _poll_offer() -> dict[str, Any] | None:
            s, cur, _ = reviewer.request(
                "GET", "/api/v1/reviews/current", params={"project_id": proj["project_id"]}
            )
            cur = _expect_status(s, cur, 200, "poll reviewer queue")
            if cur.get("selection") in {"offer", "active_lease"}:
                return cur
            return None

        cur = _poll_until("reviewer queue offer", _poll_offer, timeout_seconds=90)
        if cur["selection"] == "active_lease":
            return cur["lease"]["lease_id"]
        offer = cur["offer"]
        s, lease, _ = reviewer.request(
            "POST",
            "/api/v1/reviews/claim",
            headers={"Idempotency-Key": str(uuid4())},
            json_body={
                "project_id": offer["project_id"],
                "queue_entry_id": offer["queue_entry_id"],
            },
        )
        lease = _expect_status(s, lease, 201, "claim review lease")
        return lease["lease_id"]

    lease1_id = _claim_review_lease()
    st, ctx1, _ = reviewer.request("GET", f"/api/v1/reviews/leases/{lease1_id}/context")
    _expect_status(st, ctx1, 200, "read round 1 review context")

    # Reviewer requests revision with a blocking finding.
    st, dec1, _ = reviewer.request(
        "POST",
        f"/api/v1/reviews/leases/{lease1_id}/decision",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "decision": "needs_revision",
            "summary": "Demo revision round: confirm counts were cross-checked against events.jsonl.",
            "findings": [
                {
                    "finding_kind": "blocking",
                    "area": "summary.json",
                    "issue": "Verification note requested for demo walkthrough.",
                    "required_fix": "Resubmit with a finding response confirming per-service totals.",
                }
            ],
        },
    )
    dec1 = _expect_status(st, dec1, 201, "record needs_revision decision")

    # Retrieve exact finding_id from review chain.
    st, chain, _ = submitter.request("GET", f"/api/v1/tasks/{task_id}/review-chain")
    chain = _expect_status(st, chain, 200, "read review chain")
    finding_id = chain["items"][0]["findings"][0]["finding_id"]

    # Round 2 multipart resubmission with finding_responses.
    ctype, multipart_body = encode_multipart_submission(
        build_incident_zip_bytes("correct"),
        [
            {
                "finding_id": finding_id,
                "response_text": "Verified every per-service total and error count against events.jsonl.",
            }
        ],
    )
    v2_key = str(uuid4())
    st, v2_receipt, _ = submitter.request(
        "POST",
        f"/api/v1/tasks/{task_id}/submissions",
        headers={
            "X-Task-Assignment-Id": assignment_id,
            "Idempotency-Key": v2_key,
        },
        raw_body=multipart_body,
        content_type=ctype,
    )
    _expect_status(st, v2_receipt, 202, "submit human-review v2 with finding_responses")
    v2_outcome = _wait_for_submission_stage(submitter, task_id, v2_key, "review_pending")

    lease2_id = _claim_review_lease()
    st, dec2, _ = reviewer.request(
        "POST",
        f"/api/v1/reviews/leases/{lease2_id}/decision",
        headers={"Idempotency-Key": str(uuid4())},
        json_body={
            "decision": "accept",
            "summary": "All blocking findings resolved and counts verified.",
            "resolutions": [
                {
                    "finding_id": finding_id,
                    "result": "resolved",
                    "rationale": "Contributor addressed the verification note and POST checks passed.",
                }
            ],
        },
    )
    dec2 = _expect_status(st, dec2, 201, "record accept decision")

    return {
        "project_id": proj["project_id"],
        "task_id": task_id,
        "v1_submission_id": v1_outcome["submission_id"],
        "v2_submission_id": v2_outcome["submission_id"],
        "revision_review_id": dec1["review_id"],
        "revision_reviewer_contribution_id": dec1["reviewer_contribution_id"],
        "accept_review_id": dec2["review_id"],
        "accept_reviewer_contribution_id": dec2["reviewer_contribution_id"],
        "final_acceptance_id": dec2["final_acceptance_id"],
        "submitter_contribution_id": dec2["submitter_contribution_id"],
    }


def _check_finance_self_service(submitter: ApiClient) -> dict[str, Any]:
    """Read contributor Finance earnings and bank-account surfaces."""
    st_e, earnings, _ = submitter.request("GET", "/api/v1/finance/me/earnings")
    st_b, accounts, _ = submitter.request("GET", "/api/v1/finance/me/bank-accounts")
    return {
        "earnings_status": st_e,
        "earnings_count": len(earnings.get("items", [])) if isinstance(earnings, dict) else None,
        "bank_accounts_status": st_b,
        "bank_accounts_count": len(accounts.get("items", [])) if isinstance(accounts, dict) else None,
    }


def cmd_walkthrough(args: argparse.Namespace) -> int:
    """Run the end-to-end walkthrough against the local demo sandbox."""
    state_dir = Path(args.state_dir).resolve()
    state_file = state_dir / "state.json"
    if not state_file.exists():
        raise DemoError(
            f"Demo sandbox state not found at {state_file}. Run `python3 scripts/demo_sandbox.py up` first."
        )
    state = json.loads(state_file.read_text(encoding="utf-8"))
    api_url = args.api_url or state["api_url"]

    def _persona_client(role: str) -> tuple[ApiClient, str]:
        env = parse_env_file(state_dir / "tokens" / f"{role}.env")
        token = env.get("WORKSTREAM_TOKEN")
        actor_id = env.get("WORKSTREAM_ACTOR_PROFILE_ID")
        if not token or not actor_id:
            raise DemoError(f"Missing demo persona credentials for {role}. Re-run `up`.")
        return ApiClient(api_url, token), actor_id

    manager, _ = _persona_client("manager")
    finance, _ = _persona_client("finance")
    submitter, submitter_id = _persona_client("submitter")
    reviewer, reviewer_id = _persona_client("reviewer")

    summary: dict[str, Any] = {"api_url": api_url, "mode": args.mode}
    if args.mode in {"full", "auto-accept"}:
        print("[Branch A] Running human_review_required=false (skip -> PRE reject -> POST fail -> auto-accept)...")
        summary["auto_accept"] = run_auto_accept_branch(
            manager=manager,
            finance=finance,
            submitter=submitter,
            submitter_id=submitter_id,
            pre_checker=state["pre_checker"],
            post_checker=state["post_checker"],
        )
    if args.mode in {"full", "human-review"}:
        print("[Branch B] Running human_review_required=true (needs_revision -> finding_responses -> accept)...")
        summary["human_review"] = run_human_review_branch(
            manager=manager,
            finance=finance,
            submitter=submitter,
            reviewer=reviewer,
            submitter_id=submitter_id,
            reviewer_id=reviewer_id,
            pre_checker=state["pre_checker"],
            post_checker=state["post_checker"],
        )

    print("[Finance] Checking contributor Finance self-service endpoints...")
    summary["finance"] = _check_finance_self_service(submitter)

    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print("\nWorkstream end-to-end walkthrough PASSED:")
        if "auto_accept" in summary:
            a = summary["auto_accept"]
            print(
                f"  Auto-accept project {a['project_id']}: PRE refused ({a['pre_rejected_code']}), "
                f"v1 revised, v2 accepted -> ContributionRecord {a['contribution_id']} ({a['acceptance_source']})"
            )
        if "human_review" in summary:
            h = summary["human_review"]
            print(
                f"  Human-review project {h['project_id']}: revision review {h['revision_review_id']} "
                f"-> v2 accept review {h['accept_review_id']} -> FinalAcceptance {h['final_acceptance_id']} "
                f"& submitter ContributionRecord {h['submitter_contribution_id']}"
            )
        fin = summary["finance"]
        print(
            f"  Finance self-service: earnings HTTP {fin['earnings_status']}, "
            f"bank-accounts HTTP {fin['bank_accounts_status']}"
        )
    return 0


def run_hosted_read_only(api_url: str, token: str | None) -> dict[str, Any]:
    """Run non-destructive health, identity, project, contribution, and Finance checks on a hosted API."""
    public_client = ApiClient(api_url, timeout=30)
    h_status, h_body, _ = public_client.request("GET", "/api/v1/health")
    _expect_status(h_status, h_body, 200, "hosted /api/v1/health")
    r_status, r_body, _ = public_client.request("GET", "/api/v1/ready")
    _expect_status(r_status, r_body, 200, "hosted /api/v1/ready")

    report: dict[str, Any] = {
        "api_url": require_safe_api_url(api_url),
        "mode": "read_only",
        "health": h_body,
        "ready": r_body,
        "authenticated": False,
    }
    if not token:
        return report

    client = ApiClient(api_url, token, timeout=30)
    st_me, me, _ = client.request("GET", "/api/v1/actors/me")
    me = _expect_status(st_me, me, 200, "hosted /api/v1/actors/me")
    report["authenticated"] = True
    report["actor_profile_id"] = me.get("actor_profile_id")
    report["actor_kind"] = me.get("actor_kind")

    checks = (
        ("projects", "/api/v1/actors/me/projects"),
        ("assignments", "/api/v1/actors/me/assignments"),
        ("contributions", "/api/v1/actors/me/contributions"),
        ("finance_earnings", "/api/v1/finance/me/earnings"),
        ("finance_bank_accounts", "/api/v1/finance/me/bank-accounts"),
    )
    surfaces: dict[str, Any] = {}
    for label, path in checks:
        st, body, _ = client.request("GET", path)
        count = len(body.get("items", [])) if isinstance(body, dict) and isinstance(body.get("items"), list) else None
        surfaces[label] = {"http_status": st, "item_count": count}

    # Optional operator checks (403 is normal for non-operators).
    st_lc, lc_body, _ = client.request("GET", "/api/v1/operations/review-lifecycle")
    if st_lc == 200 and isinstance(lc_body, dict):
        surfaces["operator_review_lifecycle"] = {
            "http_status": 200,
            "phase": lc_body.get("phase"),
            "generation": lc_body.get("generation"),
        }
    st_ri, ri_body, _ = client.request("GET", "/api/v1/operations/external-checker-registry/runner-images")
    if st_ri == 200 and isinstance(ri_body, dict):
        surfaces["operator_runner_images"] = {
            "http_status": 200,
            "image_count": len(ri_body.get("images", [])),
        }
    report["surfaces"] = surfaces
    return report


def cmd_hosted_walkthrough(args: argparse.Namespace) -> int:
    """Evaluate a hosted HTTPS Workstream deployment (read-only by default, or opt-in --full)."""
    api_url = require_safe_api_url(args.api_url)
    if not args.full:
        token = os.environ.get(args.token_env, "").strip() or None
        report = run_hosted_read_only(api_url, token)
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(f"Hosted Workstream evaluation ({report['api_url']}):")
            print(f"  /api/v1/health: {report['health'].get('status')}")
            print(f"  /api/v1/ready:  {report['ready'].get('status')}")
            if not report["authenticated"]:
                print(
                    f"  Auth:           unauthenticated (set {args.token_env} or run "
                    "`workstream login --device` to inspect actor & Finance surfaces)"
                )
            else:
                print(f"  Actor profile:  {report['actor_profile_id']} ({report['actor_kind']})")
                for name, info in report["surfaces"].items():
                    print(f"  {name:26s}: {info}")
        return 0

    # Opt-in --full multi-actor hosted walkthrough.
    def _need_env(var_name: str) -> str:
        val = os.environ.get(var_name, "").strip()
        if not val:
            raise DemoError(f"--full hosted walkthrough requires environment variable {var_name}.")
        return val

    if not (
        args.pre_registry_entry_id
        and args.pre_registry_entry_digest
        and args.post_registry_entry_id
        and args.post_registry_entry_digest
    ):
        raise DemoError(
            "--full hosted walkthrough requires --pre-registry-entry-id, --pre-registry-entry-digest, "
            "--post-registry-entry-id, and --post-registry-entry-digest for the hosted incident_summary checker."
        )

    manager = ApiClient(api_url, _need_env(args.manager_token_env))
    finance = ApiClient(api_url, _need_env(args.finance_token_env))
    submitter = ApiClient(api_url, _need_env(args.submitter_token_env))
    st, sub_me, _ = submitter.request("GET", "/api/v1/actors/me")
    submitter_id = _expect_status(st, sub_me, 200, "hosted submitter whoami")["actor_profile_id"]

    pre_checker = {
        "registry_entry_id": args.pre_registry_entry_id,
        "registry_entry_digest": args.pre_registry_entry_digest,
    }
    post_checker = {
        "registry_entry_id": args.post_registry_entry_id,
        "registry_entry_digest": args.post_registry_entry_digest,
    }
    summary: dict[str, Any] = {"api_url": api_url, "mode": f"hosted-{args.mode}"}
    if args.mode in {"full", "auto-accept"}:
        summary["auto_accept"] = run_auto_accept_branch(
            manager=manager,
            finance=finance,
            submitter=submitter,
            submitter_id=submitter_id,
            pre_checker=pre_checker,
            post_checker=post_checker,
        )
    if args.mode in {"full", "human-review"}:
        reviewer = ApiClient(api_url, _need_env(args.reviewer_token_env))
        st, rev_me, _ = reviewer.request("GET", "/api/v1/actors/me")
        reviewer_id = _expect_status(st, rev_me, 200, "hosted reviewer whoami")["actor_profile_id"]
        summary["human_review"] = run_human_review_branch(
            manager=manager,
            finance=finance,
            submitter=submitter,
            reviewer=reviewer,
            submitter_id=submitter_id,
            reviewer_id=reviewer_id,
            pre_checker=pre_checker,
            post_checker=post_checker,
        )
    summary["finance"] = _check_finance_self_service(submitter)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Show local demo sandbox status, API health, and generated persona env files."""
    state_dir = Path(args.state_dir).resolve()
    env_file = state_dir / "demo.env"
    if not env_file.exists():
        print(f"No local demo sandbox initialized in {state_dir}. Run `python3 scripts/demo_sandbox.py up`.")
        return 1
    env = parse_env_file(env_file)
    api_url = f"http://127.0.0.1:{env.get('WORKSTREAM_API_HOST_PORT', '18080')}"
    print(f"Local demo sandbox ({env.get('COMPOSE_PROJECT_NAME')}):")
    print(f"  API URL: {api_url}")
    try:
        st_h, h, _ = ApiClient(api_url, timeout=5).request("GET", "/api/v1/health")
        st_r, r, _ = ApiClient(api_url, timeout=5).request("GET", "/api/v1/ready")
        print(f"  Health:  HTTP {st_h} {h}")
        print(f"  Ready:   HTTP {st_r} {r}")
    except DemoError as exc:
        print(f"  API:     unreachable ({exc})")
    tokens_dir = state_dir / "tokens"
    if tokens_dir.exists():
        files = sorted(p.name for p in tokens_dir.glob("*.env"))
        print(f"  Tokens:  {', '.join(files) if files else '(none)'}")
    _run(_compose_cmd(env_file, "ps", profiles=("backend", "agent-loop", "finance")), check=False)
    return 0


def cmd_down(args: argparse.Namespace) -> int:
    """Stop the local demo sandbox and optionally remove volumes and .demo state."""
    state_dir = Path(args.state_dir).resolve()
    env_file = state_dir / "demo.env"
    if env_file.exists():
        down_args = ["down"]
        if args.volumes:
            down_args.append("--volumes")
        _run(_compose_cmd(env_file, *down_args, profiles=("backend", "agent-loop", "finance")))
    else:
        print(f"No demo.env found in {state_dir}; nothing to stop.")
    if args.purge and state_dir.exists():
        shutil.rmtree(state_dir)
        print(f"Removed {state_dir}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Self-service Workstream v0.1 local & hosted demo sandbox runner."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_up = sub.add_parser("up", help="Start isolated local Docker sandbox and mint all 6 demo personas.")
    p_up.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    p_up.add_argument("--project-name", default="ws-demo-local")
    p_up.add_argument("--api-port", type=int, default=18080)
    p_up.add_argument("--postgres-port", type=int, default=15443)
    p_up.add_argument("--redis-port", type=int, default=16389)
    p_up.add_argument("--minio-api-port", type=int, default=19010)
    p_up.add_argument("--minio-console-port", type=int, default=19011)
    p_up.add_argument("--registry-port", type=int, default=15010)
    p_up.add_argument("--with-finance", action="store_true", help="Also start the local finance-worker profile.")
    p_up.add_argument("--skip-build", action="store_true", help="Skip rebuilding Compose images.")
    p_up.set_defaults(func=cmd_up)

    p_walk = sub.add_parser("walkthrough", help="Run the full end-to-end lifecycle demo against the local sandbox.")
    p_walk.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    p_walk.add_argument("--api-url", default=None)
    p_walk.add_argument("--mode", choices=("full", "auto-accept", "human-review"), default="full")
    p_walk.add_argument("--json", action="store_true")
    p_walk.set_defaults(func=cmd_walkthrough)

    p_host = sub.add_parser(
        "hosted-walkthrough",
        help="Evaluate a hosted HTTPS Workstream deployment (read-only by default, or --full).",
    )
    p_host.add_argument("--api-url", default=DEFAULT_HOSTED_URL)
    p_host.add_argument("--read-only", action="store_true", help="Run non-destructive health/identity/Finance checks (default).")
    p_host.add_argument("--full", action="store_true", help="Create an isolated hosted demo project using role token env vars.")
    p_host.add_argument("--mode", choices=("full", "auto-accept", "human-review"), default="full")
    p_host.add_argument("--token-env", default="WORKSTREAM_TOKEN")
    p_host.add_argument("--manager-token-env", default="WORKSTREAM_MANAGER_TOKEN")
    p_host.add_argument("--finance-token-env", default="WORKSTREAM_FINANCE_TOKEN")
    p_host.add_argument("--submitter-token-env", default="WORKSTREAM_SUBMITTER_TOKEN")
    p_host.add_argument("--reviewer-token-env", default="WORKSTREAM_REVIEWER_TOKEN")
    p_host.add_argument("--pre-registry-entry-id", default=None)
    p_host.add_argument("--pre-registry-entry-digest", default=None)
    p_host.add_argument("--post-registry-entry-id", default=None)
    p_host.add_argument("--post-registry-entry-digest", default=None)
    p_host.add_argument("--json", action="store_true")
    p_host.set_defaults(func=cmd_hosted_walkthrough)

    p_status = sub.add_parser("status", help="Inspect local demo sandbox health and persona files.")
    p_status.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    p_status.set_defaults(func=cmd_status)

    p_down = sub.add_parser("down", help="Stop the local demo sandbox.")
    p_down.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    p_down.add_argument("--volumes", action="store_true", help="Also remove Compose volumes.")
    p_down.add_argument("--purge", action="store_true", help="Also delete the .demo state directory.")
    p_down.set_defaults(func=cmd_down)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except DemoError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
