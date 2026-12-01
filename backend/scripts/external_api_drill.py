"""Exercise current public APIs over real HTTP without product-state fixtures.

Run only through run_isolated_tests.py; see docs/engineering/external-api-drill.md.
This is a field-accounted integration probe, not production Flow certification.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.parse import unquote, urlencode, urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx

ROOT = Path(__file__).resolve().parents[1]
METHODS = {"get", "post", "put", "patch", "delete"}


def guide_payload(version):
    """A complete current guide-create input, without removed inline fields."""
    return {"version": version, "task_examples": [
        {"content": "Evaluate the assigned claim using the guide.", "title": None, "labels": []},
    ], "documents": [{"label": "project-guide.pdf", "media_type": "application/pdf"}]}


def example_commitment(examples):
    """Independent public-contract oracle; never import runtime hashing or schemas."""
    normalized = [{"content": item["content"], "title": item.get("title"),
                   "labels": item.get("labels", [])} for item in examples]
    encoded = json.dumps({"domain": "workstream.project_guide.task_examples",
                          "task_examples": normalized}, sort_keys=True,
                         separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return normalized, "sha256:" + hashlib.sha256(encoded).hexdigest()


def guide_expectations(payload, project_id, manager_id):
    """Full guide response oracle from caller inputs and independently known identity."""
    examples, digest = example_commitment(payload["task_examples"])
    values = {"project_id": project_id, "version": payload["version"], "status": "draft",
              "change_summary": payload.get("change_summary"), "task_examples": examples,
              "task_examples_hash": digest, "approved_by": None, "effective_at": None,
              "superseded_at": None, "created_by": manager_id,
              "activation_operation_id": None, "contribution_policy_id": None,
              "contribution_policy_version_id": None}
    def documents_match(documents):
        if not isinstance(documents, list) or len(documents) != len(payload["documents"]):
            return False
        ids = []
        for index, (actual, declared) in enumerate(zip(documents, payload["documents"])):
            if (not isinstance(actual, dict)
                    or set(actual) != {"document_id", "label", "media_type", "order"}
                    or not uuid_value(actual["document_id"])
                    or not strict_equal(actual["order"], index)
                    or actual["label"] != " ".join(declared["label"].split())
                    or actual["media_type"] != declared["media_type"]):
                return False
            ids.append(actual["document_id"])
        return len(set(ids)) == len(ids)

    def setup_matches(setup):
        return (isinstance(setup, dict) and set(setup) == {"id", "status"}
                and uuid_value(setup["id"]) and setup["status"] == "awaiting_documents")

    return {"values": values, "checks": {"id": uuid_value, "created_at": timestamp_value,
                                         "updated_at": timestamp_value,
                                         "documents": documents_match, "setup": setup_matches},
            "exact_fields": (*values, "id", "created_at", "updated_at", "documents", "setup")}


def guide_metadata(response):
    """PATCH returns metadata, not the create-only declaration/setup envelope."""
    return {key: value for key, value in response.items() if key not in {"documents", "setup"}}

# Frozen client expectations from spec_authorization_service.md and the closed
# administrative role contract. These are test oracles, never runtime policy.
# Do not derive them from server responses or import the server implementation.
EXPECTED_PERMISSIONS = tuple(sorted("""
actor.profile.read_self actor.profile.update_self actor.profile.read_any
actor.profile.suspend actor.profile.reactivate actor.profile.deactivate
actor.identity_link.read actor.identity_link.revoke actor.identity_link.reactivate
actor.service.provision admin_role.read admin_role.grant admin_role.revoke
project.create project.read project.setup_diagnostic.read project.effective_policy.read
project.update project.archive project.guide.manage project.guide_compilation.request
project.guide_compilation.execute project.effective_policy.manage project.task.manage
project.review_policy.manage project.role_grant.read project.role_grant.manage
task.queue.read task.claim submission.create submission.read_own submission.read_for_review
task.post_submit.route task.revision.expire task.revision.recover
checker.pre_submit.execute checker.pre_submit.finalize
checker.post_submit.execute checker.post_submit.finalize
project.guide_compilation.model.prepare project.guide_compilation.model.dispatch
project.guide_compilation.model.observe project.guide_compilation.model.complete
checker.model_call.prepare checker.model_call.dispatch checker.model_call.recover
checker.model_call.observe checker.model_call.complete checker.model_call.grant
review.queue.read review.queue.inspect review.claim review.release review.decline_preference
review.decision review.lease.force_release review.chain.read review.queue.override
contribution.read_self contribution.read_project compensation.policy.manage
compensation.adapter_binding.manage compensation.award.read compensation.delivery.reconcile
compensation.fulfillment.report compensation.fulfillment.exception.report compensation.fulfillment.source.read
outbox.dispatch task.assignment.authority_reconcile
operations.status.read operations.timer.run operations.reconcile.run operations.outbox.retry
operations.projection.rebuild operations.submission_gate.repair
operations.checker.retry artifact.binding.read artifact.replica.read artifact.receipt.read
artifact.verification_job.read artifact.verification_job.retry artifact.recovery_attempt.read
artifact.audit.read artifact.guide_source.ingest artifact.binding.create artifact.submission_source.cleanup artifact.verification.execute
artifact.pending_work.scan artifact.put_attempt.resolve artifact.guide_source.read
artifact.checker_input.materialize artifact.checker_output.write artifact.review_packet.materialize
project.model_profile.manage project.model_budget.manage project.model_call.recovery_child.authorize
audit.read audit.export
""".split()))
EXPECTED_ROLE_CONTRACT = (
    ("access_administrator", ("system",), """actor.profile.read_any actor.profile.suspend actor.profile.reactivate actor.profile.deactivate
actor.identity_link.read actor.identity_link.revoke actor.identity_link.reactivate actor.service.provision
admin_role.read admin_role.grant admin_role.revoke audit.read audit.export"""),
    ("operator", ("system",), """project.read project.setup_diagnostic.read project.effective_policy.read review.queue.inspect
review.lease.force_release contribution.read_project operations.status.read
operations.timer.run operations.reconcile.run operations.outbox.retry operations.projection.rebuild
operations.submission_gate.repair operations.checker.retry
project.model_profile.manage project.model_budget.manage project.model_call.recovery_child.authorize
artifact.binding.read artifact.replica.read artifact.receipt.read artifact.verification_job.read
artifact.verification_job.retry artifact.recovery_attempt.read artifact.audit.read audit.read"""),
    ("project_manager", ("system", "project"), """project.create project.read project.setup_diagnostic.read project.effective_policy.read project.update
project.archive project.guide.manage project.guide_compilation.request project.effective_policy.manage
project.task.manage project.review_policy.manage project.role_grant.read project.role_grant.manage
artifact.guide_source.ingest review.queue.inspect contribution.read_project compensation.award.read audit.read"""),
    ("finance_authority", ("system", "project"), """project.read contribution.read_project compensation.policy.manage compensation.adapter_binding.manage
compensation.award.read compensation.delivery.reconcile audit.read"""),
    ("audit_authority", ("system", "project"), """actor.profile.read_any actor.identity_link.read admin_role.read project.read project.setup_diagnostic.read
project.effective_policy.read project.role_grant.read review.queue.inspect review.chain.read
contribution.read_project compensation.award.read audit.read audit.export"""),
)


def catalogue_expectations():
    """Fresh expected JSON objects; callers cannot mutate the frozen oracle."""
    return {
        "permissions": {"items": [{"permission_id": value} for value in EXPECTED_PERMISSIONS], "total": 125},
        "admin-role-definitions": {"items": [
            {"role": role, "allowed_scopes": list(scopes), "permission_ids": permissions.split()}
            for role, scopes, permissions in EXPECTED_ROLE_CONTRACT], "total": 5},
    }


async def catalogue_cases(drill, admin, outsider):
    for name, expected in catalogue_expectations().items():
        route = "/api/v1/authorization/" + name
        await drill.call("catalogue_" + name, "GET", route, token=admin,
            values=expected, exact_fields=expected.keys())
        await drill.call("catalogue_unauthenticated_" + name, "GET", route, expected=401)
        await drill.call("catalogue_ungranted_" + name, "GET", route, token=outsider,
            expected=403, values={"error.code": "permission_not_granted"})


class ProbeFailure(Exception):
    """A named assertion failed; never include response bodies or credentials."""


def openapi_document(response):
    """Reject unavailable or malformed discovery without exposing response content."""
    if response.status_code != 200:
        raise ProbeFailure("openapi_document_unavailable")
    try:
        document = response.json()
    except ValueError:
        raise ProbeFailure("openapi_document_invalid") from None
    if (not isinstance(document, dict)
            or not isinstance(document.get("openapi"), str)
            or not document["openapi"].startswith("3.")
            or not isinstance(document.get("paths"), dict)):
        raise ProbeFailure("openapi_document_invalid")
    return document


def stop_server(process, *, preserving_failure):
    """Attempt bounded cleanup without replacing an existing probe failure."""
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            if not preserving_failure:
                raise ProbeFailure("server_cleanup_timeout") from None


async def wait_for_server(client, process, *, timeout_seconds=90):
    """Bound local startup by elapsed time; slow imports are not API failures."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ProbeFailure("server_startup_failed")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            response = await asyncio.wait_for(client.get("/api/v1/health"), remaining)
            if response.status_code == 200:
                return
        except (httpx.ConnectError, httpx.TimeoutException, asyncio.TimeoutError):
            pass
        await asyncio.sleep(min(0.2, max(0, deadline - time.monotonic())))
    raise ProbeFailure("server_startup_timeout")


class TokenIssuer:
    """Ephemeral local issuer; no authority grants and no production credentials."""

    def __init__(self):
        self.secret = os.urandom(32).hex()
        self.issuer = "https://flow.invalid/external-api-drill"
        self.audience = "workstream-external-api-drill"

    def issue(self, subject: str, **overrides) -> str:
        now = int(time.time())
        claims = dict(iss=self.issuer, aud=self.audience, sub=subject,
                      jti=str(uuid4()), subject_kind="human", scope="workstream:access",
                      # Rate-paced full drills can exceed ten minutes on local hosts.
                      # This is fixture lifetime only; explicit expiry probes override it.
                      iat=now, nbf=now - 5, exp=now + 3600, roles=[])
        claims.update(overrides)

        def encode(value):
            return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=")

        content = encode({"alg": "HS256", "typ": "JWT"}) + b"." + encode(claims)
        signature = hmac.new(self.secret.encode(), content, hashlib.sha256).digest()
        return (content + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()


def schema_fields(schema, document, prefix, seen=()):
    """Inventory nested fields; recursion stops, never silently grants coverage."""
    result = {prefix}
    ref = schema.get("$ref")
    if ref:
        if ref in seen or not ref.startswith("#/"):
            return result
        target = document
        for part in ref[2:].split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        result |= schema_fields(target, document, prefix, (*seen, ref))
    for name, value in schema.get("properties", {}).items():
        result |= schema_fields(value, document, f"{prefix}.{name}", seen)
    if "items" in schema:
        result |= schema_fields(schema["items"], document, prefix + "[]", seen)
    for kind in ("anyOf", "allOf", "oneOf"):
        for value in schema.get(kind, []):
            result |= schema_fields(value, document, prefix, seen)
    return result


def inventory(document):
    """Build a method/path manifest of request and response schema fields."""
    operations = {}
    for path, item in document.get("paths", {}).items():
        for method, operation in item.items():
            if method not in METHODS:
                continue
            fields = set()
            for parameter in item.get("parameters", []) + operation.get("parameters", []):
                fields |= schema_fields(parameter.get("schema", {}), document,
                                        f'{parameter["in"]}.{parameter["name"]}')
            for value in operation.get("requestBody", {}).get("content", {}).values():
                fields |= schema_fields(value.get("schema", {}), document, "body")
            for status, response in operation.get("responses", {}).items():
                for value in response.get("content", {}).values():
                    fields |= schema_fields(value.get("schema", {}), document,
                                            f"response.{status}")
            operations[f"{method.upper()} {path}"] = {
                "schema_fields": sorted(fields), "cases": [], "status": "untested",
                "field_cases": {}, "uncovered_fields": sorted(fields),
                "predicate_cases": {}, "shape_cases": {}, "request_cases": {},
            }
    return operations


def response_value(body, path):
    if path == "$":
        return body
    value = body
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise ProbeFailure("missing_response_field")
        value = value[part]
    return value


def uuid_value(value):
    return isinstance(value, str) and str(UUID(value)) == value


def timestamp_value(value):
    if not isinstance(value, str):
        return False
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.tzinfo is not None and parsed <= datetime.now(timezone.utc)


def strict_equal(actual, expected):
    """Compare JSON containers recursively without bool/integer coercion."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            strict_equal(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            strict_equal(left, right) for left, right in zip(actual, expected, strict=True))
    return actual == expected


def equality_fields(value, prefix):
    """Index only values actually compared; an empty array proves no item fields."""
    result = {prefix}
    if isinstance(value, dict):
        for key, item in value.items():
            result |= equality_fields(item, prefix + "." + key)
    elif isinstance(value, list):
        for item in value:
            result |= equality_fields(item, prefix + "[]")
    return result


def page_matches(items, expected_rows, seen, limit, identity, exact_item_fields=None):
    """Validate page identities and independent expected field values, not totals alone."""
    if not isinstance(items, list) or len(items) > limit:
        return False
    ids = []
    for row in items:
        if not isinstance(row, dict) or not isinstance(row.get(identity), str):
            return False
        if exact_item_fields is not None and set(row) != set(exact_item_fields):
            return False
        key = row[identity]
        if key not in expected_rows or key in seen or key in ids:
            return False
        if any(not strict_equal(row.get(field), value) or field not in row
               for field, value in expected_rows[key].items()):
            return False
        ids.append(key)
    return True


async def page_cases(drill, name, route, path, token, expected_rows, *,
                     identity, query=None, limit=1, total=False, exact_item_fields=None):
    """Bound traversal by known HTTP-created rows; fail on missing/foreign/repeated rows."""
    seen, cursors = set(), set()
    cursor = first_cursor = None
    query = dict(query or {}) | {"limit": limit}
    for index in range(len(expected_rows) + 1):
        params = query | ({"cursor": cursor} if cursor is not None else {})
        page_ids = set()
        def items_valid(items):
            valid = page_matches(items, expected_rows, seen, limit, identity, exact_item_fields)
            if valid:
                page_ids.update(row[identity] for row in items)
            return valid
        def cursor_valid(value):
            complete = seen | page_ids == set(expected_rows)
            if value is None:
                return complete
            return (not complete and bool(page_ids) and isinstance(value, str)
                    and 0 < len(value) <= 512 and value not in cursors)
        body = await drill.call(name + "_page_" + str(index), "GET", route,
            path=path + "?" + urlencode(params), token=token,
            values={"total": len(expected_rows)} if total else {},
            checks={"items": items_valid, "next_cursor": cursor_valid},
            exact_fields=("items", "next_cursor", "total") if total else ("items", "next_cursor"),
            fields=tuple("query." + field for field in params))
        seen |= page_ids
        cursor = body["next_cursor"]
        if cursor is None:
            return first_cursor
        first_cursor = first_cursor or cursor
        cursors.add(cursor)
    raise ProbeFailure("pagination_bound_exceeded")


def verify_response(response, expected_status, expected_values, checks=None, exact_fields=None):
    """Assert explicit status and values; malformed JSON is not a passing body."""
    if response.status_code != expected_status:
        raise ProbeFailure("unexpected_status")
    try:
        body = response.json()
    except ValueError as exc:
        raise ProbeFailure("invalid_json") from exc
    if exact_fields is not None and (not isinstance(body, dict) or set(body) != set(exact_fields)):
        raise ProbeFailure("response_shape_mismatch")
    for path, expected in expected_values.items():
        value = response_value(body, path)
        if not strict_equal(value, expected):
            raise ProbeFailure("response_value_mismatch")
    for path, check in (checks or {}).items():
        try:
            valid = check(response_value(body, path))
        except (ValueError, TypeError, OverflowError) as exc:
            raise ProbeFailure("response_predicate_failed") from exc
        if valid is not True:
            raise ProbeFailure("response_predicate_failed")
    return body


class Drill:
    """Record actual assertions separately from schema presence and denials."""

    def __init__(self, client, document, report):
        self.client, self.report = client, report
        report["operations"] = inventory(document)
        self.results = report["cases"] = []
        self.mutations = {}

    async def call(self, name, method, route, *, path=None, token=None, payload=None,
                   expected=200, values=None, fields=(), headers=None, checks=None,
                   exact_fields=None, content=None):
        operation = self.report["operations"][f"{method} {route}"]
        request_headers = {"X-Request-ID": str(uuid4()), "X-Correlation-ID": str(uuid4())}
        if token:
            request_headers["Authorization"] = f"Bearer {token}"
        if payload is not None or content is not None:
            request_headers["Idempotency-Key"] = str(uuid4())
        request_headers.update(headers or {})
        request_headers = {key: value for key, value in request_headers.items() if value is not None}
        asserted = set()
        for key, value in (values or {}).items():
            asserted |= equality_fields(value, f"response.{expected}.{key}")
        asserted |= {"header.X-Request-ID", "header.X-Correlation-ID"}
        predicates = {f"response.{expected}.{key}" for key in (checks or {})}
        shapes = {f"response.{expected}.{key}" for key in (exact_fields or ())}
        row = {"name": name, "operation": f"{method} {route}", "expected": expected,
               "actual": None, "result": "failed", "asserted_fields": [],
               "request_fields": sorted(set(fields)), "predicate_fields": [], "shape_fields": []}
        if any(previous["name"] == name for previous in self.results):
            raise ProbeFailure("duplicate_case_name")
        self.results.append(row)
        operation["cases"].append(name)
        try:
            if any(not isinstance(field, str) or not field.startswith(("body.", "query.", "path.", "header."))
                   for field in fields):
                raise ProbeFailure("invalid_request_field_annotation")
            # Respect the default 30/minute mutation budget without changing server guards.
            if method in {"POST", "PUT", "PATCH", "DELETE"} and token:
                times = self.mutations.setdefault(token, [])
                times[:] = [stamp for stamp in times if time.monotonic() - stamp < 61]
                if len(times) >= 29:
                    delay = max(0, 61 - (time.monotonic() - times[0]))
                    print(f"pacing local mutation requests for {delay:.1f}s", flush=True)
                    await asyncio.sleep(delay)
                    times[:] = [stamp for stamp in times if time.monotonic() - stamp < 61]
                times.append(time.monotonic())
            if content is not None and payload is not None:
                raise ProbeFailure("ambiguous_request_body")
            request_body = {"content": content} if content is not None else {"json": payload}
            response = await self.client.request(method, path or route,
                                                 headers=request_headers, **request_body)
            row["actual"] = response.status_code
            if response.status_code >= 400:
                try:
                    code = response.json().get("error", {}).get("code")
                    if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,99}", code):
                        row["actual_error_code"] = code
                except (ValueError, AttributeError):
                    pass
            body = verify_response(response, expected, values or {}, checks, exact_fields)
            for header in ("X-Request-ID", "X-Correlation-ID"):
                if response.headers.get(header) != request_headers[header]:
                    raise ProbeFailure("request_provenance_mismatch")
            row["result"] = "success" if expected < 300 else "expected_denial"
            row["asserted_fields"] = sorted(asserted)
            row["predicate_fields"] = sorted(predicates)
            row["shape_fields"] = sorted(shapes)
            if operation["status"] != "failed":
                operation["status"] = (
                    "partial_positive" if row["result"] == "success"
                    or operation["status"] == "partial_positive" else "denial_only"
                )
            for field in asserted:
                operation["field_cases"].setdefault(field, []).append(name)
            for kind, observed in (("predicate_cases", predicates), ("shape_cases", shapes),
                                   ("request_cases", fields)):
                for field in observed:
                    operation[kind].setdefault(field, []).append(name)
            operation["uncovered_fields"] = sorted(
                set(operation["schema_fields"]) - operation["field_cases"].keys()
            )
            print(f'{row["result"]}: {name}: {method} {route} -> {response.status_code}', flush=True)
            return body
        except Exception as exc:
            operation["status"] = "failed"
            row["failure_kind"] = type(exc).__name__
            if isinstance(exc, ProbeFailure):
                row["failure_code"] = str(exc)
            raise


async def health_cases(drill):
    """The public liveness contract is exact JSON, not database/provider readiness."""
    await drill.call("health", "GET", "/api/v1/health",
                     values={"status": "ok"}, exact_fields=("status",))


async def profile_readback(drill, token, name, expected, previous=None):
    """Check all profile fields without mistaking admission timestamps for mutations."""
    def not_older(value, field):
        return timestamp_value(value) and (previous is None or
            datetime.fromisoformat(value.replace("Z", "+00:00")) >=
            datetime.fromisoformat(previous[field].replace("Z", "+00:00")))

    return await drill.call(name, "GET", "/api/v1/actors/me", token=token,
        values=expected,
        checks={"updated_at": lambda value: not_older(value, "updated_at"),
                "last_seen_at": lambda value: not_older(value, "last_seen_at")},
        exact_fields=(*expected, "updated_at", "last_seen_at"))


async def profile_cases(drill, issuer, token):
    """Exercise display-name edits and issuer-owned email rejection with exact readbacks."""
    route = "/api/v1/actors/me"
    for name, bad in (("missing", None), ("signature", TokenIssuer().issue("outsider")),
                      ("expired", issuer.issue("outsider", exp=int(time.time()) - 60)),
                      ("issuer", issuer.issue("outsider", iss="https://wrong.invalid")),
                      ("audience", issuer.issue("outsider", aud="wrong")),
                      ("not_before", issuer.issue("outsider", nbf=int(time.time()) + 300))):
        await drill.call("token_" + name, "GET", route, token=bad, expected=401)
    actor = await drill.call("profile_self", "GET", route, token=token,
        values={"actor_kind": "human", "status": "active", "domains": ["contributor"],
                "admin_roles": [], "project_role_grants": [], "display_name": None,
                "contact_email": None},
        checks={"actor_profile_id": uuid_value, "created_at": timestamp_value,
                "updated_at": timestamp_value, "last_seen_at": timestamp_value},
        exact_fields=("actor_profile_id", "actor_kind", "status", "domains", "admin_roles",
                      "project_role_grants", "display_name", "contact_email", "created_at",
                      "updated_at", "last_seen_at"))
    stable = {key: actor[key] for key in ("actor_profile_id", "created_at", "actor_kind",
                                         "domains", "admin_roles", "project_role_grants", "status")}
    await drill.call("profile_stable_identity", "GET", route, token=token, values=stable)
    # This issuer's default fixture has no name/email claims. Contact email
    # stays issuer-owned while display name remains locally editable.
    await drill.call("profile_display_name_normalized", "PATCH", route, token=token,
        payload={"display_name": "  Display 名  "},
        values=stable | {"display_name": "Display 名", "contact_email": None})
    expected_profile = {"display_name": "Display 名", "contact_email": None}
    previous = await profile_readback(drill, token, "profile_display_name_readback",
                                      stable | expected_profile, actor)
    field, limit = "display_name", 200
    for label, value in (("text", "example"), ("limit", "x" * limit), ("null", None)):
        await drill.call(f"{field}_{label}", "PATCH", route, token=token,
                         payload={field: value}, values={field: value},
                         fields=(f"body.{field}",))
        expected_profile[field] = value
        previous = await profile_readback(drill, token, f"{field}_{label}_readback",
                                          stable | expected_profile, previous)
    for label, value in (("too_long", "x" * (limit + 1)), ("blank", "  "), ("empty", ""),
                         ("type", {"unexpected": True}), ("number", 1), ("bool", True),
                         ("array", []), ("nul", "before\x00after")):
        try:
            await drill.call(f"{field}_{label}", "PATCH", route, token=token,
                             payload={field: value}, expected=422, fields=(f"body.{field}",),
                             values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            # Retain the failed probe, then continue only if full state agrees.
            pass
        previous = await profile_readback(drill, token, f"{field}_{label}_unchanged",
                                          stable | expected_profile, previous)
    for label, payload in (
        ("email", {"contact_email": "must-not-persist@example.invalid"}),
        ("email_null", {"contact_email": None}),
        ("mixed", {"display_name": "must not persist", "contact_email": "private@example.invalid"}),
        ("mixed_invalid", {"display_name": "x" * (limit + 1), "contact_email": "private@example.invalid"}),
    ):
        await drill.call(f"profile_readonly_{label}", "PATCH", route, token=token,
            payload=payload, expected=422,
            values={"error.code": "invalid_request", "error.retryable": False})
        previous = await profile_readback(drill, token, f"profile_readonly_{label}_unchanged",
                                          stable | expected_profile, previous)
    await drill.call("empty_profile_patch", "PATCH", route, token=token, payload={}, expected=422)
    await drill.call("unknown_profile_field", "PATCH", route, token=token,
                     payload={"admin_roles": ["access_administrator"]}, expected=422)
    await drill.call("profile_unauthenticated_patch", "PATCH", route,
        payload={"display_name": "unauthorized"}, expected=401)
    await profile_readback(drill, token, "profile_failed_changes_readback",
                           stable | expected_profile, previous)
    return actor["actor_profile_id"]


async def project_cases(drill, admin, manager, outsider, manager_id):
    grant = await drill.call("grant_manager", "POST", "/api/v1/admin-role-grants", token=admin,
        payload={"target_actor_profile_id": manager_id, "role": "project_manager",
                 "scope_type": "system", "reason": "Isolated external API drill"}, expected=201)
    await catalogue_cases(drill, admin, outsider)
    await drill.call("list_system_grants", "GET", "/api/v1/admin-role-grants",
                     path="/api/v1/admin-role-grants?scope_type=system", token=admin)
    payload = {"name": "External drill", "slug": "drill-" + uuid4().hex,
               "description": "Disposable HTTP-only project"}
    key = {"Idempotency-Key": str(uuid4())}
    project = await drill.call("create_project", "POST", "/api/v1/projects", token=manager,
        payload=payload, headers=key, expected=201, values=payload,
        fields=("body.name", "body.slug", "body.description", "header.Idempotency-Key"))
    await drill.call("replay_project", "POST", "/api/v1/projects", token=manager,
        payload=payload, headers=key, expected=201, values={"id": project["id"]})
    await drill.call("conflicting_project_replay", "POST", "/api/v1/projects", token=manager,
        payload=payload | {"name": "Changed"}, headers=key, expected=409)
    route, path = "/api/v1/projects/{project_id}", f'/api/v1/projects/{project["id"]}'
    await drill.call("read_project", "GET", route, path=path, token=manager, values=payload)
    await drill.call("ungranted_project_denied", "GET", route, path=path, token=outsider, expected=404)
    await authorization_context_input_cases(drill, manager, outsider, project)
    guide_route = route + "/guides"
    guide = await drill.call("create_guide", "POST", guide_route, path=path + "/guides",
        token=manager, expected=201, payload=guide_payload("initial") |
                                            {"change_summary": "Initial draft"},
        values={"version": "initial", "status": "draft"},
        fields=("body.version", "body.change_summary"))
    gpath, groute = path + "/guides/" + guide["id"], guide_route + "/{guide_id}"
    await drill.call("patch_guide", "PATCH", groute, path=gpath, token=manager,
        payload={"change_summary": "Updated"},
        values={"change_summary": "Updated"},
        fields=("body.change_summary",))
    await policy_cases(drill, manager, groute, gpath, outsider)
    await project_field_cases(drill, manager, outsider, project, guide, manager_id)
    await project_guide_nul_cases(drill, manager)
    await guide_field_cases(drill, manager, outsider, project, manager_id)
    await guide_document_field_cases(drill, manager, outsider, project, manager_id)
    await project_role_cases(drill, manager, outsider, project, manager_id, grant["resource_id"])
    await authority_cases(drill, admin, manager, outsider, manager_id, project)
    await drill.call("revoke_manager", "POST", "/api/v1/admin-role-grants/{grant_id}/revoke",
        path=f'/api/v1/admin-role-grants/{grant["resource_id"]}/revoke', token=admin,
        payload={"reason": "Verify authority revocation"})
    await drill.call("revoked_project_creation", "POST", "/api/v1/projects", token=manager,
        payload=payload | {"slug": "revoked-" + uuid4().hex}, expected=403)


async def authorization_context_input_cases(drill, manager, outsider, project):
    """Use a real project, normal public validation and concealed ungranted access."""
    route = "/api/v1/actors/me/authorization-context"
    for name, query in (("missing", ""), ("empty", "?project_id="),
                        ("too_long", "?" + urlencode({"project_id": "x" * 101}))):
        await drill.call("context_selector_" + name, "GET", route, path=route + query,
            token=manager, expected=422,
            values={"error.code": "invalid_request", "error.retryable": False},
            fields=("query.project_id",))
    await drill.call("context_ungranted", "GET", route,
        path=route + "?" + urlencode({"project_id": project["id"]}), token=outsider,
        expected=404, values={"error.code": "project_authorization_resource_not_found"})
    await drill.call("context_unauthenticated", "GET", route,
        path=route + "?" + urlencode({"project_id": project["id"]}), expected=401)
    try:
        await drill.call("context_selector_nul", "GET", route, token=manager,
            path=route + "?" + urlencode({"project_id": "before\x00after"}), expected=422,
            values={"error.code": "invalid_request", "error.retryable": False}, fields=("query.project_id",))
    except ProbeFailure:
        pass
    await drill.call("context_selector_valid_control", "GET", route, token=manager,
        path=route + "?" + urlencode({"project_id": project["id"]}),
        values={"project_id": project["id"], "status": "active", "project_roles": []})
    await drill.call("context_invalid_project_unchanged", "GET", "/api/v1/projects/{project_id}",
        path=f'/api/v1/projects/{project["id"]}', token=manager, values=project)


async def policy_cases(drill, manager, groute, gpath, outsider):
    """Exercise explicit policy fields, defaults, validation and stored replay."""
    policies = {
        "review-policy": {"human_review_required": True, "review_preference_window_seconds": 3600,
                          "review_lease_duration_seconds": 1800},
        "revision-policy": {"max_revision_rounds": 2, "revision_deadline_hours": 24},
    }
    defaults = {
        "review-policy": {"max_active_review_leases_per_reviewer": 1, "self_review_allowed": False,
            "reject_policy": "close_task", "finding_evidence_requirement": "optional",
            "requires_second_review": False, "allowed_decisions": ["accept", "needs_revision", "reject"],
            "minimum_finding_fields": []},
        "revision-policy": {"allowed_resubmission_states": ["needs_revision"],
                            "reviewer_reassignment_rule": None},
    }
    for suffix, body in policies.items():
        key = {"If-Match": '"no-current-policy"', "Idempotency-Key": str(uuid4())}
        result = await drill.call("create_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=body, headers=key,
            values=body | defaults[suffix] | {"policy_generation": 1},
            fields=tuple("body." + field for field in body))
        await drill.call("stored_replay_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=body, headers=key, values=result)
        invalids = [("unknown", body | {"unexpected": 1})]
        for field in body:
            if field != "human_review_required":
                invalids.append((field + "_missing", {k: v for k, v in body.items() if k != field}))
                invalids.append((field + "_zero", body | {field: 0}))
            invalids.append((field + "_null", body | {field: None}))
            invalids.append((field + "_type", body | {field: {"bad": True}}))
        invalids += [(field + "_enum", body | {field: "invalid"}) for field in defaults[suffix]
                     if field not in {"reviewer_reassignment_rule"}]
        if suffix == "review-policy":
            invalids.append(("requires_second_review_true", body | {"requires_second_review": True}))
        for label, invalid in invalids:
            await drill.call(suffix + "_" + label, "PUT", groute + "/" + suffix,
                path=gpath + "/" + suffix, token=manager, payload=invalid,
                headers={"If-Match": '"no-current-policy"'}, expected=422)
        await drill.call("after_rejections_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=body, headers=key, values=result)
        await drill.call("stale_selector_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=body,
            headers={"If-Match": '"no-current-policy"'}, expected=409)
        # A fresh update with the prior selector proves rejections did not advance it.
        selector = f'"{result["id"]}.{result["policy_generation"]}.{result["policy_hash"].removeprefix("sha256:")}"'
        replacement = (body | {"human_review_required": False, "finding_evidence_requirement": "required_for_all",
                              "requires_second_review": False, "allowed_decisions": ["accept", "reject"],
                              "minimum_finding_fields": ["summary", "evidence"]}
                       if suffix == "review-policy" else
                       body | {"max_revision_rounds": 1, "revision_deadline_hours": 1,
                               "reviewer_reassignment_rule": "same_reviewer"})
        replacement_key = {"If-Match": selector, "Idempotency-Key": str(uuid4())}
        updated = await drill.call("replace_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=replacement, headers=replacement_key,
            values=defaults[suffix] | replacement | {"policy_generation": 2,
                "supersedes_policy_id": result["id"], "project_id": result["project_id"],
                "guide_version": "initial", "semantics_status": "complete"},
            checks={"id": lambda value: uuid_value(value) and value != result["id"],
                    "created_at": timestamp_value,
                    "policy_hash": lambda value: isinstance(value, str) and
                    re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None and value != result["policy_hash"]},
            fields=tuple("body." + field for field in replacement))
        await drill.call("replacement_replay_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=replacement,
            headers=replacement_key, values=updated)
        await drill.call("superseded_selector_" + suffix, "PUT", groute + "/" + suffix,
            path=gpath + "/" + suffix, token=manager, payload=body,
            headers={"If-Match": selector}, expected=409)
        await policy_field_cases(drill, manager, outsider, groute + "/" + suffix,
                                 gpath + "/" + suffix, suffix, body, defaults[suffix], updated)


def policy_selector(policy):
    """Encode the observed public policy selector without importing product code."""
    return f'"{policy["id"]}.{policy["policy_generation"]}.{policy["policy_hash"].removeprefix("sha256:")}"'


async def policy_field_cases(drill, manager, outsider, route, path, kind, required, defaults, current):
    """Prove optional fields and rejected-write selected lineage on a usable API."""
    selector = policy_selector(current)
    invalids = []
    for field in defaults:
        if field != "reviewer_reassignment_rule":
            invalids.append((field + "_null", required | {field: None}))
    if kind == "review-policy":
        invalids += [("mode_" + label, required | {"human_review_required": value})
                     for label, value in (("integer_zero", 0), ("integer_one", 1), ("string", "false"))]
        invalids += [("self_review_true", required | {"self_review_allowed": True}),
                     ("multiple_leases", required | {"max_active_review_leases_per_reviewer": 2}),
                     ("decision_item", required | {"allowed_decisions": ["approve"]}),
                     ("finding_item", required | {"minimum_finding_fields": [None]})]
    else:
        invalids += [("states_" + label, required | {"allowed_resubmission_states": value})
                     for label, value in (("empty", []), ("multiple", ["needs_revision"] * 2),
                                          ("item", ["accept"]))]
        invalids.append(("reassignment_type", required | {"reviewer_reassignment_rule": {}}))
    for label, payload in invalids:
        await drill.call(kind + "_fields_" + label, "PUT", route, path=path, token=manager,
                         payload=payload, headers={"If-Match": selector}, expected=422)
    for label, headers, status, code in (
        ("missing_selector", {"If-Match": None}, 422, "invalid_request"),
        ("unquoted_selector", {"If-Match": selector[1:-1]}, 409, "policy_precondition_invalid"),
        ("foreign_selector", {"If-Match": f'"{uuid4()}.2.{"0" * 64}"'},
         409, "policy_precondition_failed"),
        ("missing_key", {"If-Match": selector, "Idempotency-Key": None}, 422, "invalid_request"),
        ("malformed_key", {"If-Match": selector, "Idempotency-Key": "not-a-uuid"},
         422, "validation_error"),
    ):
        await drill.call(kind + "_fields_" + label, "PUT", route, path=path, token=manager,
                         payload=required, headers=headers, expected=status, values={"error.code": code})
    await drill.call(kind + "_fields_unauthorized", "PUT", route, path=path, token=outsider,
                     payload=required, headers={"If-Match": selector}, expected=403,
                     values={"error.code": "permission_not_granted"})
    # A fresh successor, not cached replay, proves the selected predecessor did
    # not advance. This does not claim that denials wrote no audit/history rows.
    omitted = {key: value for key, value in required.items() if key != "human_review_required"}
    expected = defaults | omitted
    if kind == "review-policy":
        expected |= {"human_review_required": current["human_review_required"], "semantics_format": "v2"}
    next_policy = await policy_successor(drill, manager, route, path, kind + "_fields_omission",
                                        omitted, expected, current, hash_changed=True)
    if kind == "review-policy":
        explicit = required | {"finding_evidence_requirement": "required_for_blocking",
                               "minimum_finding_fields": ["summary"]}
        expected = defaults | explicit | {"semantics_format": "v2"}
    else:
        explicit = required | {"allowed_resubmission_states": ["needs_revision"],
                               "reviewer_reassignment_rule": None}
        expected = defaults | explicit
    await policy_successor(drill, manager, route, path, kind + "_fields_explicit",
                           explicit, expected, next_policy, hash_changed=kind == "review-policy")


async def policy_successor(drill, token, route, path, name, payload, semantics, previous, *, hash_changed):
    """Require exact next selected generation, identity and full policy semantics."""
    return await drill.call(name, "PUT", route, path=path, token=token, payload=payload,
        headers={"If-Match": policy_selector(previous)},
        values=semantics | {"project_id": previous["project_id"], "guide_version": previous["guide_version"],
                           "policy_generation": previous["policy_generation"] + 1,
                           "supersedes_policy_id": previous["id"], "semantics_status": "complete"},
        checks={"id": lambda value: uuid_value(value) and value != previous["id"],
                "created_at": timestamp_value,
                "policy_hash": lambda value: isinstance(value, str) and
                re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None and
                (value != previous["policy_hash"]) == hash_changed},
        exact_fields=previous.keys(), fields=tuple("body." + field for field in payload))


async def project_guide_nul_cases(drill, token):
    """Reject invalid text; PATCH {} checks public fields, not hidden history."""
    route = "/api/v1/projects"
    for field in ("name", "slug", "description"):
        body = {"name": "Unicode é project", "slug": "probe-" + uuid4().hex,
                "description": "Valid description"}
        headers = {"Idempotency-Key": str(uuid4())}
        try:
            await drill.call("project_nul_" + field, "POST", route, token=token,
                payload=body | {field: "before\x00after"}, headers=headers, expected=422,
                values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            pass
        project = await drill.call("project_control_" + field, "POST", route, token=token,
            payload=body, headers=headers, expected=201, values=body)
        await drill.call("project_readback_" + field, "GET", route + "/{project_id}",
            path=route + "/" + project["id"], token=token,
            values=project, exact_fields=project.keys())
    groute, gpath = route + "/{project_id}/guides", route + "/" + project["id"] + "/guides"
    for field in ("version", "change_summary"):
        body = guide_payload("probe-" + uuid4().hex) | {"change_summary": "Valid summary"}
        headers = {"Idempotency-Key": str(uuid4())}
        try:
            await drill.call("guide_create_nul_" + field, "POST", groute, path=gpath, token=token,
                payload=body | {field: "before\x00after"}, headers=headers, expected=422,
                values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            pass
        guide = await drill.call("guide_create_control_" + field, "POST", groute, path=gpath,
            token=token, payload=body, headers=headers, expected=201,
            values={k: v for k, v in body.items() if k != "documents"})
    guide = guide_metadata(guide)
    for field in ("change_summary",):
        headers = {"Idempotency-Key": str(uuid4())}
        try:
            await drill.call("guide_patch_nul_" + field, "PATCH", groute + "/{guide_id}",
                path=gpath + "/" + guide["id"], token=token,
                payload={field: "before\x00after"}, headers=headers, expected=422,
                values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            pass
        guide = await drill.call("guide_patch_unchanged_" + field, "PATCH", groute + "/{guide_id}",
            path=gpath + "/" + guide["id"], token=token, payload={},
            values={key: value for key, value in guide.items() if key != "updated_at"},
            exact_fields=guide.keys())
        guide = await drill.call("guide_patch_control_" + field, "PATCH", groute + "/{guide_id}",
            path=gpath + "/" + guide["id"], token=token,
            payload={field: "Valid updated é text"}, headers=headers,
            values={key: ("Valid updated é text" if key == field else value)
                    for key, value in guide.items() if key != "updated_at"},
            exact_fields=guide.keys())


async def guide_field_cases(drill, manager, outsider, project, manager_id):
    """Current guide inputs, locked examples, rejection recovery and exact replay."""
    route = "/api/v1/projects/{project_id}/guides"
    path = f'/api/v1/projects/{project["id"]}/guides'
    controls = [
        ("minimal", [{"content": "Assess the claim."}], None),
        ("metadata", [{"content": "  名 claim\nDetails  ", "title": "Unicode é", "labels": ["quality", "名"]},
                      {"content": "Second ordered example", "title": "", "labels": []}], "s" * 1000),
        ("content_limit", [{"content": "c" * 65536}], ""),
        ("metadata_limits", [{"content": "Claim", "title": "t" * 500, "labels": ["l" * 100] * 20}], None),
        ("count_limit", [{"content": str(i)} for i in range(100)], None),
    ]
    for label, examples, summary in controls:
        body = guide_payload("fields-" + uuid4().hex) | {"task_examples": examples}
        if label != "minimal":
            body["change_summary"] = summary
        key = {"Idempotency-Key": str(uuid4())}
        current = await drill.call("guide_fields_" + label, "POST", route, path=path,
            token=manager, payload=body, headers=key, expected=201,
            fields=("body.version", "body.change_summary", "body.task_examples",
                    "body.task_examples[].content", "body.task_examples[].title", "body.task_examples[].labels"),
            **guide_expectations(body, project["id"], manager_id))
        await drill.call("guide_fields_replay_" + label, "POST", route, path=path,
            token=manager, payload=body, headers=key, expected=201,
            values=current, exact_fields=current.keys())
        await drill.call("guide_fields_mismatch_" + label, "POST", route, path=path,
            token=manager, payload=body | {"change_summary": "Different"}, headers=key, expected=409)
        current = guide_metadata(current)
        await drill.call("guide_fields_current_" + label, "PATCH", route + "/{guide_id}",
            path=path + "/" + current["id"], token=manager, payload={},
            values={k: v for k, v in current.items() if k != "updated_at"}, exact_fields=current.keys())
    invalid = [("examples_null", {"task_examples": None}),
               ("examples_empty", {"task_examples": []}),
               ("examples_object", {"task_examples": {}}),
               ("examples_count", {"task_examples": [{"content": "Claim"}] * 101}),
               ("examples_aggregate", {"task_examples": [{"content": "c" * 65536}] * 2}),
               ("removed_inline", {"content_markdown": "Old body"}),
               ("summary_limit", {"change_summary": "s" * 1001}),
               ("summary_object", {"change_summary": {}}),
               ("version_null", {"version": None}), ("version_object", {"version": {}})]
    example_faults = [("content_missing", {}), ("content_blank", {"content": " \n\t"}),
                      ("content_null", {"content": None}), ("content_number", {"content": 1}),
                      ("content_limit", {"content": "c" * 65537}),
                      ("extra", {"content": "Claim", "private": True})]
    for field in ("content", "title", "labels"):
        example_faults.append((field + "_nul", {"content": "Claim", field:
            ["bad\x00label"] if field == "labels" else "bad\x00text"}))
    for label, value in (("title_limit", "t" * 501), ("title_object", {})):
        example_faults.append((label, {"content": "Claim", "title": value}))
    for label, value in (("labels_null", None), ("labels_type", "label"),
                         ("labels_count", ["label"] * 21), ("label_empty", [""]),
                         ("label_limit", ["l" * 101]), ("label_number", [1])):
        example_faults.append((label, {"content": "Claim", "labels": value}))
    invalid.extend((label, {"task_examples": [example]}) for label, example in example_faults)
    for label, changes in invalid:
        body = guide_payload("invalid-" + uuid4().hex)
        key = {"Idempotency-Key": str(uuid4())}
        try:
            await drill.call("guide_invalid_" + label, "POST", route, path=path,
                token=manager, payload=body | changes, headers=key, expected=422,
                values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            pass
        await drill.call("guide_recovery_" + label, "POST", route, path=path,
            token=manager, payload=body, headers=key, expected=201,
            **guide_expectations(body, project["id"], manager_id))
    read_route, read_path = route + "/{guide_id}", path + "/" + current["id"]
    for label, payload in (("examples", {"task_examples": [{"content": "Changed"}]}),
                           ("version", {"version": "replacement"}),
                           ("hash", {"task_examples_hash": "sha256:" + "0" * 64}),
                           ("removed_inline", {"content_markdown": "Removed"}),
                           ("summary_type", {"change_summary": 1}),
                           ("summary_limit", {"change_summary": "s" * 1001})):
        await drill.call("guide_patch_invalid_" + label, "PATCH", read_route, path=read_path,
            token=manager, payload=payload, expected=422)
        await drill.call("guide_patch_preserved_" + label, "PATCH", read_route, path=read_path,
            token=manager, payload={}, values={k: v for k, v in current.items() if k != "updated_at"},
            exact_fields=current.keys())
    await drill.call("guide_patch_unauthorized", "PATCH", read_route, path=read_path,
        token=outsider, payload={"change_summary": "Unauthorized"}, expected=403)
    for label, value in (("maximum", "s" * 1000), ("null", None), ("empty", "")):
        key = {"Idempotency-Key": str(uuid4())}
        body = {"change_summary": value}
        current = await drill.call("guide_patch_valid_" + label, "PATCH", read_route, path=read_path,
            token=manager, payload=body, headers=key,
            values={k: v for k, v in current.items() if k != "updated_at"} | body,
            checks={"updated_at": timestamp_value}, exact_fields=current.keys())
        await drill.call("guide_patch_replay_" + label, "PATCH", read_route, path=read_path,
            token=manager, payload=body, headers=key, values=current, exact_fields=current.keys())


async def guide_document_field_cases(drill, manager, outsider, project, manager_id):
    """Close declaration fields on the original guide-create API, not upload routes."""
    route = "/api/v1/projects/{project_id}/guides"
    path = f'/api/v1/projects/{project["id"]}/guides'
    types = ("application/pdf",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "application/vnd.openxmlformats-officedocument.presentationml.presentation")
    declarations = [{"label": "  Guide\t 名   notes  ", "media_type": types[0]},
                    {"label": "d" * 500, "media_type": types[1]},
                    {"label": "Slides", "media_type": types[2]}]
    for label, documents in (("types", declarations), ("count_limit", [
            {"label": f"Document {i}", "media_type": types[i % 3]} for i in range(100)])):
        body = guide_payload("documents-" + uuid4().hex) | {"documents": documents}
        key = {"Idempotency-Key": str(uuid4())}
        result = await drill.call("guide_documents_" + label, "POST", route, path=path,
            token=manager, payload=body, headers=key, expected=201,
            **guide_expectations(body, project["id"], manager_id))
        await drill.call("guide_documents_" + label + "_replay", "POST", route, path=path,
            token=manager, payload=body, headers=key, expected=201,
            values=result, exact_fields=result.keys())
        await drill.call("guide_documents_" + label + "_changed_order", "POST", route, path=path,
            token=manager, payload=body | {"documents": list(reversed(documents))},
            headers=key, expected=409, values={"error.code": "idempotency_mismatch"})
    valid = {"label": "Guide", "media_type": types[0]}
    invalids = [("null", None), ("empty", []), ("object", {}),
                ("overflow", [valid] * 101), ("duplicate", [valid, valid]),
                ("normalized_duplicate", [valid, valid | {"label": " Guide "}])]
    for field in ("label", "media_type"):
        invalids.append((field + "_missing", [{k: v for k, v in valid.items() if k != field}]))
        for label, value in (("null", None), ("object", {}), ("bool", True), ("empty", "")):
            invalids.append((field + "_" + label, [valid | {field: value}]))
    for label, value in (("overflow", "d" * 501), ("blank", " \t\n "),
                         ("nul", "bad\x00label"), ("locator", "https://example.invalid/guide")):
        invalids.append(("label_" + label, [valid | {"label": value}]))
    invalids += [("unsupported_type", [valid | {"media_type": "text/plain"}]),
                 ("extra", [valid | {"storage_key": "not-client-owned"}])]
    for label, documents in invalids:
        body = guide_payload("recovery-" + uuid4().hex)
        key = {"Idempotency-Key": str(uuid4())}
        try:
            await drill.call("guide_documents_invalid_" + label, "POST", route, path=path,
                token=manager, payload=body | {"documents": documents}, headers=key, expected=422)
        except ProbeFailure:
            pass
        await drill.call("guide_documents_recovery_" + label, "POST", route, path=path,
            token=manager, payload=body, headers=key, expected=201,
            **guide_expectations(body, project["id"], manager_id))
    body = guide_payload("authority-" + uuid4().hex)
    for label, token, status in (("no_auth", None, 401), ("ungranted", outsider, 403)):
        await drill.call("guide_create_" + label, "POST", route, path=path,
            token=token, payload=body, expected=status)
    for label, key in (("missing", None), ("malformed", "invalid-key")):
        await drill.call("guide_create_key_" + label, "POST", route, path=path,
            token=manager, payload=body, headers={"Idempotency-Key": key}, expected=422)


async def project_field_cases(drill, manager, outsider, project, guide, manager_id):
    """Input boundaries and current-state checks using public project operations."""
    route = "/api/v1/projects"
    for field in ("name", "slug", "description"):
        body = {"name": "Type test", "slug": "type-" + uuid4().hex}
        for label, value in (("object", {}), ("number", 1), ("array", [])):
            await drill.call(f"project_{field}_{label}", "POST", route, token=manager,
                payload=body | {field: value}, expected=422, fields=("body." + field,))
        if field != "description":
            await drill.call(f"project_{field}_missing", "POST", route, token=manager,
                payload={k: v for k, v in body.items() if k != field}, expected=422)
            await drill.call(f"project_{field}_null", "POST", route, token=manager,
                payload=body | {field: None}, expected=422)
    await drill.call("project_extra", "POST", route, token=manager,
        payload={"name": "Extra", "slug": "extra", "status": "active"}, expected=422)
    await drill.call("project_duplicate_slug", "POST", route, token=manager,
        payload={"name": "Duplicate", "slug": project["slug"]}, expected=409,
        values={"error.code": "project_slug_conflict"})
    for label, key in (("missing", None), ("malformed", "bad-key")):
        await drill.call("project_key_" + label, "POST", route, token=manager,
            payload={"name": "Key test", "slug": "key-" + uuid4().hex},
            headers={"Idempotency-Key": key}, expected=422)
    at_limit = {"name": "n" * 200, "slug": "s" * 120, "description": None}
    limit_project = await drill.call("project_maximum_lengths", "POST", route, token=manager,
        payload=at_limit, expected=201, values=at_limit | {"status": "draft"},
        checks={"id": uuid_value, "created_at": timestamp_value, "updated_at": timestamp_value},
        exact_fields=("id", "name", "slug", "description", "status", "created_at", "updated_at"))
    await drill.call("project_maximum_readback", "GET", route + "/{project_id}",
        path=route + "/" + limit_project["id"], token=manager, values=limit_project)
    groute = route + "/{project_id}/guides"
    gpath = f'{route}/{project["id"]}/guides'
    gbody = guide_payload("v" * 50)
    boundary_guide = await drill.call("guide_maximum_version", "POST", groute,
        path=gpath, token=manager, payload=gbody, expected=201,
        **guide_expectations(gbody, project["id"], manager_id))
    boundary_guide = guide_metadata(boundary_guide)
    for field in gbody:
        await drill.call("guide_" + field + "_missing", "POST", groute, path=gpath, token=manager,
            payload={k: v for k, v in gbody.items() if k != field}, expected=422)
    # These probes are independent. Preserve every failure and continue to the next field.
    # Never alter the expected 422 to match an observed server error.
    for field, maximum in (("name", 200), ("slug", 120), ("version", 50)):
        body = ({"name": "Overflow", "slug": "overflow-" + uuid4().hex}
                if field != "version" else guide_payload("overflow"))
        failed_key = {"Idempotency-Key": str(uuid4())}
        try:
            await drill.call("overflow_" + field, "POST", route if field != "version" else groute,
                path=route if field != "version" else gpath, token=manager,
                payload=body | {field: "x" * (maximum + 1)}, expected=422, headers=failed_key,
                fields=("body." + field,))
        except ProbeFailure:
            pass
        await drill.call("overflow_" + field + "_retry_after_rollback", "POST",
            route if field != "version" else groute, path=route if field != "version" else gpath,
            token=manager, payload=body, headers=failed_key, expected=201,
            **(guide_expectations(body, project["id"], manager_id) if field == "version"
               else {"values": body}))
    # A new-key no-op PATCH returns current guide state, not a cached replay response.
    await drill.call("guide_current_state_after_overflow", "PATCH", groute + "/{guide_id}",
        path=gpath + "/" + boundary_guide["id"], token=manager, payload={},
        values={key: value for key, value in boundary_guide.items() if key != "updated_at"})
    await drill.call("guide_foreign_actor_patch", "PATCH", groute + "/{guide_id}",
        path=gpath + "/" + guide["id"], token=outsider,
        payload={"change_summary": "Unauthorized replacement"}, expected=403)
    await drill.call("guide_foreign_actor_patch_unchanged", "PATCH", groute + "/{guide_id}",
        path=gpath + "/" + guide["id"], token=manager, payload={},
        values={"id": guide["id"], "project_id": project["id"], "version": "initial",
                "status": "draft", "change_summary": "Updated",
                "created_by": manager_id, "created_at": guide["created_at"]})
    try:
        await drill.call("guide_rejects_removed_inline_body", "PATCH", groute + "/{guide_id}",
            path=gpath + "/" + guide["id"], token=manager,
            payload={"content_markdown": None}, expected=422)
    except ProbeFailure:
        pass
    await drill.call("guide_rejected_body_unchanged", "PATCH", groute + "/{guide_id}",
        path=gpath + "/" + guide["id"], token=manager, payload={},
        values={"change_summary": "Updated"})


async def authority_cases(drill, admin, manager, outsider, manager_id, project):
    """Prove scoped authority against a real second project and lifecycle reads."""
    other = await drill.call("second_project", "POST", "/api/v1/projects", token=manager,
        payload={"name": "Foreign project", "slug": "foreign-" + uuid4().hex}, expected=201)
    outsider_body = await drill.call("scoped_actor", "GET", "/api/v1/actors/me", token=outsider)
    scoped_id = outsider_body["actor_profile_id"]
    await drill.call("grant_scoped_manager", "POST", "/api/v1/admin-role-grants", token=admin,
        payload={"target_actor_profile_id": scoped_id, "role": "project_manager",
                 "scope_type": "project", "scope_project_id": project["id"],
                 "reason": "Exact-project test"}, expected=201)
    route = "/api/v1/projects/{project_id}"
    await drill.call("scoped_project_control", "GET", route,
                     path=f'/api/v1/projects/{project["id"]}', token=outsider,
                     values={"id": project["id"]})
    await drill.call("foreign_project_denial", "GET", route,
                     path=f'/api/v1/projects/{other["id"]}', token=outsider, expected=404)
    await drill.call("scoped_authorization_context", "GET", "/api/v1/actors/me/authorization-context",
        path=f'/api/v1/actors/me/authorization-context?project_id={project["id"]}', token=outsider,
        values={"project_id": project["id"], "admin_roles": ["project_manager"]})
    await drill.call("context_stored_foreign_project", "GET", "/api/v1/actors/me/authorization-context",
        path=f'/api/v1/actors/me/authorization-context?project_id={other["id"]}', token=outsider,
        expected=404, values={"error.code": "project_authorization_resource_not_found"})
    for suffix in ("contributor-candidates", "role-grants"):
        await drill.call("list_" + suffix, "GET", route + "/" + suffix,
            path=f'/api/v1/projects/{project["id"]}/{suffix}?limit=1', token=outsider)
        await drill.call("invalid_limit_" + suffix, "GET", route + "/" + suffix,
            path=f'/api/v1/projects/{project["id"]}/{suffix}?limit=0', token=outsider, expected=422,
            fields=("query.limit",))
    for suffix in ("", "/identity-links", "/admin-role-grants"):
        await drill.call("admin_actor_read" + suffix, "GET", "/api/v1/actors/{actor_profile_id}" + suffix,
            path=f"/api/v1/actors/{manager_id}" + suffix + ("?scope_type=system" if suffix == "/admin-role-grants" else ""),
            token=admin)
    actor_route = "/api/v1/actors/{actor_profile_id}"
    actor_path = f"/api/v1/actors/{scoped_id}"
    known = {"actor_profile_id": scoped_id, "actor_kind": "human", "status": "active",
             "provisioning_method": "automatic_first_access", "service_identity": None,
             "display_name": None, "created_at": outsider_body["created_at"],
             "suspended_at": None, "reactivated_at": None, "deactivated_at": None}
    current = await drill.call("admin_human_profile_fields", "GET", actor_route,
        path=actor_path, token=admin, values=known,
        checks={"updated_at": timestamp_value, "last_seen_at": timestamp_value},
        exact_fields=(*known, "updated_at", "last_seen_at"))
    for read_route, read_path, name in ((actor_route, actor_path, "profile"),
                                      (actor_route + "/identity-links", actor_path + "/identity-links", "identity")):
        await drill.call("admin_" + name + "_unauthenticated", "GET", read_route,
                         path=read_path, expected=401)
        await drill.call("admin_" + name + "_ungranted", "GET", read_route,
                         path=read_path, token=manager, expected=403,
                         values={"error.code": "permission_not_granted"})
    for action in ("suspend", "reactivate", "deactivate"):
        mutation_route, mutation_path = actor_route + "/" + action, actor_path + "/" + action
        key = await lifecycle_reason_cases(drill, admin, "actor_" + action,
            mutation_route, mutation_path, actor_route, actor_path, current)
        await lifecycle_admission_cases(drill, "actor_" + action, mutation_route, mutation_path,
                                        admin, manager)
        await drill.call("actor_" + action + "_admission_unchanged", "GET", actor_route,
            path=actor_path, token=admin, values=current, exact_fields=current.keys())
        payload = {"reason": "  " + "é" * 250 + "  "}
        changed = await drill.call("actor_" + action, "POST", mutation_route,
            path=mutation_path, token=admin, payload=payload, headers=key,
            values={"resource_type": "actor_profile", "resource_id": scoped_id,
                    "version": None, "http_status": 200},
            exact_fields=("resource_type", "resource_id", "version", "http_status"))
        state = {"suspend": "suspended", "reactivate": "active", "deactivate": "deactivated"}[action]
        transition_field = {"suspend": "suspended_at", "reactivate": "reactivated_at",
                            "deactivate": "deactivated_at"}[action]
        expected = {key: value for key, value in current.items()
                    if key not in {"updated_at", transition_field}}
        expected["status"] = state
        if action == "reactivate":
            expected["suspended_at"] = None
        current = await drill.call("actor_" + action + "_readback", "GET", actor_route,
            path=actor_path, token=admin, values=expected,
            checks={"updated_at": timestamp_value, transition_field: timestamp_value},
            exact_fields=current.keys())
        await drill.call("actor_" + action + "_replay", "POST", mutation_route,
            path=mutation_path, token=admin, payload={"reason": payload["reason"].strip()},
            headers=key, values=changed,
            exact_fields=changed.keys())
        await drill.call("actor_" + action + "_mismatch", "POST", mutation_route,
            path=mutation_path, token=admin, payload={"reason": "Changed"}, headers=key, expected=409,
            values={"error.code": "idempotency_mismatch"})
        await drill.call("actor_" + action + "_repeated_transition", "POST", mutation_route,
            path=mutation_path, token=admin, payload=payload, expected=409,
            values={"error.code": {"suspend": "actor_already_suspended", "reactivate": "actor_not_suspended",
                                    "deactivate": "actor_deactivated_terminal"}[action]})
        await drill.call("actor_" + action + "_replay_unchanged", "GET", actor_route,
            path=actor_path, token=admin, values=current, exact_fields=current.keys())
        if action == "reactivate":
            await drill.call("reactivated_self_write", "PATCH", "/api/v1/actors/me", token=outsider,
                payload={"display_name": "Reactivated owner"}, values={"display_name": "Reactivated owner"})
            current = await drill.call("reactivated_admin_readback", "GET", actor_route,
                path=actor_path, token=admin,
                values={key: value for key, value in current.items()
                        if key not in {"display_name", "updated_at", "last_seen_at"}}
                       | {"display_name": "Reactivated owner"},
                checks={"updated_at": timestamp_value, "last_seen_at": timestamp_value},
                exact_fields=current.keys())
        else:
            if action == "suspend":
                await drill.call("suspended_self_read_denied", "GET", "/api/v1/actors/me",
                    token=outsider, expected=403, values={"error.code": "actor_suspended"})
                current = await drill.call("suspended_self_read_admin_baseline", "GET", actor_route,
                    path=actor_path, token=admin,
                    values=current,
                    exact_fields=current.keys())
            else:
                await drill.call("deactivated_self_read_denied", "GET", "/api/v1/actors/me", token=outsider,
                    expected=403, values={"error.code": "actor_deactivated"})
            await drill.call(action + "_self_write_denied", "PATCH", "/api/v1/actors/me", token=outsider,
                payload={"display_name": "Forbidden change"}, expected=403,
                values={"error.code": "actor_suspended" if action == "suspend" else "actor_deactivated"})
            await drill.call(action + "_write_unchanged", "GET", "/api/v1/actors/{actor_profile_id}",
                path=f"/api/v1/actors/{scoped_id}", token=admin,
                values=current, exact_fields=current.keys())
    await drill.call("deactivated_actor_cannot_reactivate", "POST", "/api/v1/actors/{actor_profile_id}/reactivate",
        path=f"/api/v1/actors/{scoped_id}/reactivate", token=admin,
        payload={"reason": "Attempt forbidden terminal transition"}, expected=409,
        values={"error.code": "actor_deactivated_terminal"})


def qualification_invalids(valid):
    """Independent malformed shapes and cross-field contradictions for the public input."""
    for field in valid:
        omitted = deepcopy(valid)
        del omitted[field]
        yield "missing_" + field, omitted
        for name, value in (("null", None), ("type", 7)):
            yield name + "_" + field, valid | {field: value}
    for snapshot in ("skills_snapshot", "reputation_snapshot"):
        for field in valid[snapshot]:
            omitted = deepcopy(valid)
            del omitted[snapshot][field]
            yield "missing_" + snapshot + "_" + field, omitted
        for name, changes in (
            ("no_refs", {"reference_ids": []}),
            ("available_with_reason", {"unavailable_reason": "no_record"}),
            ("unavailable_with_refs", {"availability": "unavailable", "unavailable_reason": "no_record"}),
            ("unavailable_no_reason", {"availability": "unavailable", "reference_ids": []}),
            ("unknown_availability", {"availability": "pending"}),
            ("null_refs", {"reference_ids": None}),
            ("too_many", {"reference_ids": ["ref:" + str(i) for i in range(21)]}),
            ("too_long", {"reference_ids": ["x" * 121]}),
            ("url", {"reference_ids": ["https://example.invalid/ref"]}),
            ("extra", {"private_note": "not permitted"}),
        ):
            invalid = deepcopy(valid)
            invalid[snapshot].update(changes)
            yield snapshot + "_" + name, invalid
    for name, field, value in (
        ("prior_too_many", "prior_project_work_refs", [str(uuid4()) for _ in range(21)]),
        ("prior_bad_uuid", "prior_project_work_refs", ["bad"]),
        ("prior_bool", "prior_project_work_refs", [True]),
        ("external_too_many", "external_expertise_refs", ["ref:" + str(i) for i in range(21)]),
        ("external_too_long", "external_expertise_refs", ["x" * 121]),
        ("external_url", "external_expertise_refs", ["https://example.invalid/ref"]),
        ("external_bool", "external_expertise_refs", [True]),
    ):
        yield name, valid | {field: value}
    yield "extra", valid | {"private_note": "not permitted"}


def project_grant_read_expectations(receipt, qualification, manager_id, manager_grant_id, reason):
    """Independent full public grant contract from known HTTP-issued authority."""
    snapshot = dict(id=receipt["qualification_snapshot_id"], requested_role=receipt["role"],
                    captured_by_actor_profile_id=manager_id,
                    captured_by_admin_role_grant_id=manager_grant_id, **qualification)
    values = {key: receipt[key] for key in ("id", "project_id", "actor_profile_id", "role", "status", "version")}
    values.update(grant_method="manual", granted_by_actor_profile_id=manager_id,
                  granted_by_admin_role_grant_id=manager_grant_id, grant_reason=reason,
                  revoked_by_actor_profile_id=None, revoked_at=None, revoked_reason=None)
    exact_fields = (*values, "granted_at", "qualification_snapshot")
    values.update({"qualification_snapshot." + key: value for key, value in snapshot.items()})
    return dict(values=values, exact_fields=exact_fields, checks={
        "granted_at": timestamp_value, "qualification_snapshot.captured_at": timestamp_value,
        "qualification_snapshot": lambda row: isinstance(row, dict) and set(row) == set(snapshot) | {"captured_at"}})


async def project_role_cases(drill, manager, contributor, project, manager_id, manager_grant_id):
    """Issue exact-project grants, observe actual access, then revoke it."""
    actor = await drill.call("role_target_identity", "GET", "/api/v1/actors/me", token=contributor)
    route = "/api/v1/projects/{project_id}/role-grants"
    path = f'/api/v1/projects/{project["id"]}/role-grants'
    qualification = {
        "skills_snapshot": {"availability": "available", "reference_ids": ["x" * 120] + ["skill:" + str(i) for i in range(19)],
                            "unavailable_reason": None},
        "reputation_snapshot": {"availability": "available", "reference_ids": ["x" * 120] + ["rep:" + str(i) for i in range(19)],
                                "unavailable_reason": None},
        "prior_project_work_refs": [str(uuid4()) for _ in range(20)],
        "external_expertise_refs": ["x" * 120] + ["expertise:" + str(i) for i in range(19)],
    }
    recovery_key = {"Idempotency-Key": str(uuid4())}
    await drill.call("qualification_empty_baseline", "GET", route,
        path=path, token=manager, values={"items": [], "next_cursor": None})
    for name, invalid in qualification_invalids(qualification):
        try:
            await drill.call("qualification_" + name, "POST", route, path=path, token=manager,
                payload={"target_actor_profile_id": actor["actor_profile_id"], "role": "submitter",
                         "qualification": invalid, "reason": "Invalid qualification probe"},
                headers=recovery_key, expected=422, fields=("body.qualification",))
        except ProbeFailure:
            pass
        await drill.call("qualification_unchanged_" + name, "GET", route,
            path=path, token=manager, values={"items": [], "next_cursor": None})
    for role in ("submitter", "reviewer"):
        before = await drill.call("qualification_before_limits_" + role, "GET", route,
            path=path, token=manager)
        try:
            boundary = await drill.call("qualification_combined_limits_" + role, "POST", route,
                path=path, token=manager, headers={"Idempotency-Key": str(uuid4())},
                payload={"target_actor_profile_id": actor["actor_profile_id"], "role": role,
                         "qualification": qualification, "reason": "Exact project contribution role"},
                expected=201, values={"role": role, "status": "active", "version": 1},
                checks={"id": uuid_value})
        except ProbeFailure:
            await drill.call("qualification_failed_state_" + role, "GET", route,
                path=path, token=manager, values=before)
            await drill.call("qualification_failed_access_" + role, "GET", "/api/v1/projects/{project_id}",
                path=f'/api/v1/projects/{project["id"]}', token=contributor, expected=404)
            continue
        await drill.call("qualification_limits_readback_" + role, "GET", route + "/{grant_id}",
            path=path + "/" + boundary["id"], token=manager,
            values={"qualification_snapshot." + field: value for field, value in qualification.items()})
        await drill.call("qualification_limits_revoke_" + role, "POST", route + "/{grant_id}/revoke",
            path=path + "/" + boundary["id"] + "/revoke", token=manager,
            payload={"reason": "End combined-boundary probe"}, values={"status": "revoked", "version": 2})
    populated = deepcopy(qualification)
    for field in ("skills_snapshot", "reputation_snapshot"):
        populated[field]["reference_ids"] = populated[field]["reference_ids"][:1]
    for field in ("prior_project_work_refs", "external_expertise_refs"):
        populated[field] = populated[field][:1]
    control = await drill.call("qualification_populated_control", "POST", route, path=path,
        token=manager, payload={"target_actor_profile_id": actor["actor_profile_id"], "role": "submitter",
                               "qualification": populated, "reason": "Independent populated field control"},
        expected=201, checks={"id": uuid_value}, values={"status": "active", "role": "submitter"})
    await drill.call("qualification_populated_readback", "GET", route + "/{grant_id}",
        path=path + "/" + control["id"], token=manager,
        values={"qualification_snapshot." + field: value for field, value in populated.items()})
    await drill.call("qualification_populated_revoke", "POST", route + "/{grant_id}/revoke",
        path=path + "/" + control["id"] + "/revoke", token=manager,
        payload={"reason": "End independent field control"}, values={"status": "revoked", "version": 2})
    # Preserve independent small positive/replay/lifecycle controls even if a
    # combined maximum exposes a product defect. Never lower its expected 201.
    qualification = {
        "skills_snapshot": {"availability": "available", "reference_ids": ["skill:drill"],
                            "unavailable_reason": None},
        "reputation_snapshot": {"availability": "unavailable", "reference_ids": [],
                                "unavailable_reason": "no_record"},
        "prior_project_work_refs": [], "external_expertise_refs": ["expertise:drill"],
    }
    receipt_fields = ("id", "qualification_snapshot_id", "project_id", "actor_profile_id", "role", "status", "version")
    valid_body = dict(target_actor_profile_id=actor["actor_profile_id"], role="submitter",
                      qualification=qualification, reason="Outer field probe")
    malformed_reasons = (("missing", {}), ("null", {"reason": None}), ("object", {"reason": {}}),
                         ("empty", {"reason": ""}), ("padding", {"reason": " padded "}),
                         ("nul", {"reason": "before\x00after"}), ("overflow", {"reason": "é" * 251}))
    invalid_bodies = [("missing_" + field, {key: value for key, value in valid_body.items() if key != field})
                      for field in valid_body]
    invalid_bodies += [("target_uuid", valid_body | {"target_actor_profile_id": "bad-uuid"}),
                       ("extra", valid_body | {"status": "active"})]
    invalid_bodies += [("reason_" + name, valid_body | changes) for name, changes in malformed_reasons if changes]
    history = await drill.call("project_outer_field_baseline", "GET", route, path=path, token=manager)
    for name, invalid in invalid_bodies:
        try:
            await drill.call("project_issue_" + name, "POST", route, path=path, token=manager,
                payload=invalid, headers=recovery_key, expected=422,
                values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            pass
        await drill.call("project_issue_" + name + "_unchanged", "GET", route, path=path,
            token=manager, values=history, exact_fields=history.keys())
    for role in ("submitter", "reviewer"):
        body = {"target_actor_profile_id": actor["actor_profile_id"], "role": role,
                "qualification": qualification, "reason": "Exact project contribution role"}
        key = recovery_key if role == "submitter" else {"Idempotency-Key": str(uuid4())}
        try:
            result = await drill.call("issue_project_" + role, "POST", route, path=path, token=manager,
                payload=body, headers=key, expected=201,
                values={"project_id": project["id"], "actor_profile_id": actor["actor_profile_id"],
                        "role": role, "status": "active", "version": 1},
                checks={"id": uuid_value, "qualification_snapshot_id": uuid_value}, exact_fields=receipt_fields)
        except ProbeFailure:
            await drill.call("failed_grant_no_active_row_" + role, "GET", route,
                path=path + f"?role={role}&status=active", token=manager,
                values={"items": [], "next_cursor": None})
            await drill.call("failed_grant_no_access_" + role, "GET", "/api/v1/projects/{project_id}",
                path=f'/api/v1/projects/{project["id"]}', token=contributor, expected=404)
            continue
        read_path = path + "/" + result["id"]
        stored = await drill.call("read_project_" + role, "GET", route + "/{grant_id}",
            path=read_path, token=manager,
            **project_grant_read_expectations(result, qualification, manager_id, manager_grant_id, body["reason"]))
        await drill.call("replay_project_" + role, "POST", route, path=path, token=manager,
            payload=body, headers=key, expected=201, values=result, exact_fields=receipt_fields)
        await drill.call("project_issue_replay_unchanged_" + role, "GET", route + "/{grant_id}",
            path=read_path, token=manager, values=stored, exact_fields=stored.keys())
        await drill.call("contributor_project_access_" + role, "GET", "/api/v1/projects/{project_id}",
            path=f'/api/v1/projects/{project["id"]}', token=contributor,
            values={"id": project["id"], "name": project["name"], "status": "draft"},
            exact_fields=("id", "name", "status"))
        await drill.call("contributor_context_" + role, "GET", "/api/v1/actors/me/authorization-context",
            path=f'/api/v1/actors/me/authorization-context?project_id={project["id"]}', token=contributor,
            values={"actor_profile_id": actor["actor_profile_id"], "project_id": project["id"],
                    "status": "active", "admin_roles": [], "project_roles": [role],
                    "effective_action_ids": ["project.read"]},
            exact_fields=("actor_profile_id", "project_id", "status", "admin_roles",
                          "project_roles", "effective_action_ids"))
        revoke_key = {"Idempotency-Key": str(uuid4())}
        for name, invalid in malformed_reasons:
            try:
                await drill.call("project_revoke_" + role + "_" + name, "POST", route + "/{grant_id}/revoke",
                    path=read_path + "/revoke", token=manager, payload=invalid, headers=revoke_key, expected=422,
                    values={"error.code": "invalid_request", "error.retryable": False})
            except ProbeFailure:
                pass
            await drill.call("project_revoke_" + role + "_" + name + "_unchanged", "GET", route + "/{grant_id}",
                path=read_path, token=manager, values=stored, exact_fields=stored.keys())
        revoke_body = {"reason": "End role probe"}
        revoked = await drill.call("revoke_project_" + role, "POST", route + "/{grant_id}/revoke",
            path=read_path + "/revoke", token=manager, payload=revoke_body, headers=revoke_key,
            values=result | {"status": "revoked", "version": 2}, exact_fields=receipt_fields)
        revoked_stored = await drill.call("revoked_grant_readback_" + role, "GET", route + "/{grant_id}",
            path=read_path, token=manager,
            values={key: value for key, value in stored.items() if key != "revoked_at"}
                   | {"status": "revoked", "version": 2, "revoked_reason": "End role probe",
                      "revoked_by_actor_profile_id": manager_id},
            checks={"revoked_at": timestamp_value}, exact_fields=stored.keys())
        for name, replay_body, replay_key, status, code in (
            ("replay", revoke_body, revoke_key, 200, None),
            ("mismatch", {"reason": "Different reason"}, revoke_key, 409, "idempotency_mismatch"),
            ("already_revoked", revoke_body, {"Idempotency-Key": str(uuid4())}, 409, "project_role_grant_already_revoked"),
        ):
            await drill.call("project_revoke_" + role + "_" + name, "POST", route + "/{grant_id}/revoke",
                path=read_path + "/revoke", token=manager, payload=replay_body, headers=replay_key,
                expected=status, values={"error.code": code} if code else revoked,
                exact_fields=None if code else receipt_fields)
            await drill.call("project_revoke_" + role + "_" + name + "_unchanged", "GET", route + "/{grant_id}",
                path=read_path, token=manager, values=revoked_stored, exact_fields=revoked_stored.keys())
        await drill.call("revoked_contributor_read_" + role, "GET", "/api/v1/projects/{project_id}",
            path=f'/api/v1/projects/{project["id"]}', token=contributor, expected=404)
        await drill.call("revoked_contributor_context_" + role, "GET", "/api/v1/actors/me/authorization-context",
            path=f'/api/v1/actors/me/authorization-context?project_id={project["id"]}', token=contributor,
            expected=404, values={"error.code": "project_authorization_resource_not_found"})
    # Human-confirmed v0.1 scope has two roles. Do not implement adjudication to pass this probe.
    try:
        await drill.call("unsupported_adjudicator_rejected", "POST", route, path=path, token=manager,
            payload={"target_actor_profile_id": actor["actor_profile_id"], "role": "adjudicator",
                     "qualification": qualification, "reason": "Unsupported role negative probe"},
            expected=422)
    except ProbeFailure:
        pass
    await drill.call("unsupported_adjudicator_no_active_grant", "GET", route,
        path=path + "?status=active", token=manager, values={"items": [], "next_cursor": None})
    await drill.call("unsupported_adjudicator_no_access", "GET", "/api/v1/projects/{project_id}",
        path=f'/api/v1/projects/{project["id"]}', token=contributor, expected=404)


async def service_actor_cases(drill, issuer, admin, outsider):
    """Provision through HTTP and prove binding, replay, privacy and revocation."""
    route = "/api/v1/service-actors"
    subject = "é" * 100
    payload = {"service_identity": "workstream.review.projection", "subject": subject,
               "reason": "é" * 250}
    for label, token, status in (("missing_auth", None, 401), ("ungranted", outsider, 403)):
        await drill.call("service_" + label, "POST", route, token=token, payload=payload,
                         expected=status)
    for field in payload:
        invalids = (("missing", {k: v for k, v in payload.items() if k != field}),
                    ("null", payload | {field: None}), ("object", payload | {field: {}}),
                    ("empty", payload | {field: ""}))
        for label, invalid in invalids:
            await drill.call(f"service_{field}_{label}", "POST", route, token=admin,
                             payload=invalid, expected=422, fields=("body." + field,))
    for field, value, label in (("subject", " padded ", "padding"),
        ("subject", "é" * 101, "utf8_overflow"), ("reason", "é" * 251, "utf8_overflow"),
        ("service_identity", "unregistered.service", "unknown_identity"),
        ("unexpected", True, "extra")):
        await drill.call("service_" + field + "_" + label, "POST", route, token=admin,
                         payload=payload | {field: value}, expected=422)
    for label, value in (("missing_key", None), ("malformed_key", "not-a-uuid")):
        await drill.call("service_" + label, "POST", route, token=admin, payload=payload,
                         headers={"Idempotency-Key": value}, expected=422,
                         fields=("header.Idempotency-Key",))
    key = {"Idempotency-Key": str(uuid4())}
    for label, subject_value in (("embedded_nul", "service\x00subject"), ("nul_only", "\x00")):
        try:
            await drill.call("service_subject_" + label, "POST", route, token=admin,
                             payload=payload | {"subject": subject_value}, headers=key,
                             expected=422, values={"error.code": "invalid_request", "error.retryable": False},
                             fields=("body.subject", "header.Idempotency-Key"))
        except ProbeFailure:
            pass  # Keep the failed case and still exercise independent same-key recovery.
    created = await drill.call("service_provision", "POST", route, token=admin,
        payload=payload, headers=key, expected=201,
        values={"service_identity": payload["service_identity"], "actor_status": "active",
                "identity_link_status": "active", "provisioning_method": "manual_service_provisioning"},
        checks={"actor_profile_id": uuid_value, "created_at": timestamp_value, "linked_at": timestamp_value},
        exact_fields=("actor_profile_id", "service_identity", "actor_status", "identity_link_status",
                      "provisioning_method", "created_at", "linked_at"),
        fields=tuple("body." + field for field in payload))
    await drill.call("service_replay", "POST", route, token=admin, payload=payload,
                     headers=key, expected=201, values=created)
    await drill.call("service_key_conflict", "POST", route, token=admin,
                     payload=payload | {"subject": "different-subject"}, headers=key, expected=409,
                     values={"error.code": "idempotency_mismatch"})
    for label, changes in (("duplicate", {}), ("identity", {"subject": "other-service"}),
                           ("subject", {"service_identity": "workstream.artifact.verifier"})):
        await drill.call("service_binding_conflict_" + label, "POST", route, token=admin,
            payload=payload | changes, expected=409,
            values={"error.code": "identity_subject_already_linked" if label == "subject"
                                   else "service_identity_already_provisioned"})
    actor_id = created["actor_profile_id"]
    actor_route = "/api/v1/actors/{actor_profile_id}"
    actor_path = f"/api/v1/actors/{actor_id}"
    service_profile = await drill.call("service_persisted_profile", "GET", actor_route, path=actor_path, token=admin,
        values={"actor_profile_id": actor_id, "actor_kind": "service", "status": "active",
                "provisioning_method": "manual_service_provisioning", "display_name": None,
                "service_identity": payload["service_identity"], "suspended_at": None,
                "reactivated_at": None, "deactivated_at": None, "created_at": created["created_at"],
                "last_seen_at": None}, checks={"updated_at": timestamp_value},
        exact_fields=("actor_profile_id", "actor_kind", "status", "provisioning_method",
                      "display_name", "service_identity", "suspended_at", "reactivated_at",
                      "deactivated_at", "created_at", "updated_at", "last_seen_at"))
    await drill.call("service_conflicts_preserved_profile", "GET", actor_route, path=actor_path,
        token=admin, values=service_profile, exact_fields=service_profile.keys())
    link = await drill.call("service_persisted_identity", "GET", actor_route + "/identity-links",
        path=actor_path + "/identity-links", token=admin,
        values={"actor_profile_id": actor_id, "subject_kind": "service", "status": "active",
                "revoked_at": None, "reactivated_at": None},
        checks={"identity_link_id": uuid_value, "linked_at": timestamp_value},
        exact_fields=("identity_link_id", "actor_profile_id", "subject_kind", "status", "linked_at",
                      "last_verified_at", "revoked_at", "reactivated_at"))
    service = issuer.issue(subject, subject_kind="service", scope="workstream:service")
    # An established service identity is not an administrative grant.
    await drill.call("service_cannot_provision", "POST", route, token=service,
                     payload=payload, expected=403)
    link = await drill.call("service_link_baseline", "GET", actor_route + "/identity-links",
        path=actor_path + "/identity-links", token=admin,
        values={key: value for key, value in link.items() if key != "last_verified_at"},
        checks={"last_verified_at": lambda value: value is None or timestamp_value(value)})
    for action, state in (("revoke", "revoked"), ("reactivate", "active")):
        mutation = "/api/v1/actor-identity-links/{identity_link_id}/" + action
        path = f'/api/v1/actor-identity-links/{link["identity_link_id"]}/{action}'
        mutation_key = await lifecycle_reason_cases(drill, admin, "link_" + action, mutation, path,
            actor_route + "/identity-links", actor_path + "/identity-links", link)
        await lifecycle_admission_cases(drill, "link_" + action, mutation, path, admin, outsider)
        await drill.call("link_" + action + "_admission_unchanged", "GET", actor_route + "/identity-links",
            path=actor_path + "/identity-links", token=admin, values=link, exact_fields=link.keys())
        result = await drill.call("service_link_" + action, "POST", mutation,
            path=path, token=admin, payload={"reason": " Verify binding lifecycle "}, headers=mutation_key,
            values={"resource_type": "actor_identity_link", "resource_id": link["identity_link_id"],
                    "version": None, "http_status": 200},
            exact_fields=("resource_type", "resource_id", "version", "http_status"))
        changed_timestamp = "revoked_at" if action == "revoke" else "reactivated_at"
        expected_link = link | {"status": state}
        if action == "reactivate":
            expected_link["revoked_at"] = None
        link = await drill.call("service_link_" + action + "_readback", "GET", actor_route + "/identity-links",
            path=actor_path + "/identity-links", token=admin,
            values={key: value for key, value in expected_link.items() if key != changed_timestamp},
            checks={changed_timestamp: timestamp_value}, exact_fields=link.keys())
        await drill.call("service_link_" + action + "_replay", "POST", mutation,
            path=path, token=admin, payload={"reason": "Verify binding lifecycle"},
            headers=mutation_key, values=result)
        await drill.call("service_link_" + action + "_mismatch", "POST", mutation,
            path=path, token=admin, payload={"reason": "Changed"}, headers=mutation_key, expected=409,
            values={"error.code": "idempotency_mismatch"})
        await drill.call("service_link_" + action + "_repeated_transition", "POST", mutation,
            path=path, token=admin, payload={"reason": "Repeat transition"}, expected=409,
            values={"error.code": "identity_link_already_revoked" if action == "revoke" else "identity_link_not_revoked"})
        await drill.call("service_link_" + action + "_replay_unchanged", "GET", actor_route + "/identity-links",
            path=actor_path + "/identity-links", token=admin, values=link, exact_fields=link.keys())
        await drill.call("service_link_" + action + "_admission", "POST", route, token=service,
            payload=payload, expected=403,
            values={"error.code": "identity_link_revoked" if action == "revoke" else "permission_not_granted"})


async def lifecycle_reason_cases(drill, admin, name, mutation, path, read_route, read_path, current):
    """Retain each failed reason probe and verify state before continuing."""
    key = {"Idempotency-Key": str(uuid4())}
    for label, invalid in lifecycle_reason_inputs():
        try:
            await drill.call(f"{name}_{label}", "POST", mutation, path=path,
                token=admin, payload=invalid, headers=key, expected=422,
                values={"error.code": "invalid_request", "error.retryable": False})
        except ProbeFailure:
            pass
        await drill.call(f"{name}_{label}_unchanged", "GET", read_route,
            path=read_path, token=admin, values=current, exact_fields=current.keys())
    return key


def lifecycle_reason_inputs():
    """Named contract partitions shared by the five lifecycle mutations."""
    return (("missing", {}), ("null", {"reason": None}), ("integer", {"reason": 7}),
            ("bool", {"reason": True}), ("array", {"reason": []}), ("empty", {"reason": ""}),
            ("blank", {"reason": " \t\n "}), ("nul", {"reason": "bad\x00reason"}),
            ("ascii_overflow", {"reason": "a" * 501}), ("overflow", {"reason": "é" * 251}),
            ("extra", {"reason": "Valid", "unexpected": True}))


async def lifecycle_admission_cases(drill, name, route, path, admin, outsider):
    """Reject bad keys, authority and targets before the valid transition."""
    for label, key in (("missing_key", None), ("malformed_key", "invalid-key")):
        await drill.call(name + "_" + label, "POST", route, path=path, token=admin,
            payload={"reason": "Admission probe"}, headers={"Idempotency-Key": key}, expected=422)
    for label, token, status in (("no_auth", None, 401), ("ungranted", outsider, 403)):
        await drill.call(name + "_" + label, "POST", route, path=path, token=token,
            payload={"reason": "Admission probe"}, expected=status)
    prefix, _, action = path.rsplit("/", 2)
    for label, target, status in (("malformed_target", "invalid-uuid", 422),
                                   ("absent_target", str(uuid4()), 404)):
        await drill.call(name + "_" + label, "POST", route, path=f"{prefix}/{target}/{action}",
            token=admin, payload={"reason": "Admission probe"}, expected=status)


async def isolation(metadata_path, *, require_empty=True):
    """Require an owned database; empty at startup, populated only for owner probes."""
    metadata = json.loads(metadata_path.read_text())
    url = os.environ.get("WORKSTREAM_DATABASE_URL", "")
    parsed = urlsplit(url)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if not (parsed.scheme == "postgresql+asyncpg" and parsed.hostname == "127.0.0.1"
            and not parsed.query and not parsed.fragment
            and re.fullmatch(r"workstream_test_[a-f0-9]{12}", parsed.path[1:])
            and re.fullmatch(r"workstream_role_[a-f0-9]{12}", unquote(parsed.username or ""))
            and metadata.get("schema_version") == 2 and metadata.get("database_provisioned") is True
            and metadata.get("database_cleanup_complete") is False
            and metadata.get("tree_sha") == sha
            and metadata.get("database_name") == parsed.path[1:]
            and metadata.get("database_role") == unquote(parsed.username or "")):
        raise ProbeFailure("isolation_required")
    connection = await asyncpg.connect(url.replace("postgresql+asyncpg:", "postgresql:", 1))
    try:
        row = await connection.fetchrow("select current_database() as db, current_user as role, "
                                        "(select count(*) from actor_profiles) as actors")
        if (row["db"] != metadata["database_name"] or row["role"] != metadata["database_role"]
                or (require_empty and row["actors"])):
            raise ProbeFailure("fresh_owned_database_required")
    finally:
        await connection.close()
    return url, sha


async def run(args, report, *, scenario=None, environment=None):
    url, sha = await isolation(args.isolation_metadata)
    if (ROOT / ".env").exists():
        raise ProbeFailure("ambient_backend_env_file_forbidden")
    issuer = TokenIssuer()
    env = {"WORKSTREAM_DATABASE_URL": url, "WORKSTREAM_ENVIRONMENT": "local",
           "WORKSTREAM_AUTH_PROVIDER": "flow", "WORKSTREAM_TOKEN_ISSUER": issuer.issuer,
           "WORKSTREAM_TOKEN_AUDIENCE": issuer.audience,
           "WORKSTREAM_FLOW_AUTH_LOCAL_HMAC_SECRET": issuer.secret,
           "WORKSTREAM_API_RATE_LIMIT_KEY_SECRET": base64.b64encode(os.urandom(32)).decode(),
           "WORKSTREAM_PAGINATION_CURSOR_HMAC_SECRET": base64.b64encode(os.urandom(32)).decode(),
           "WORKSTREAM_ARTIFACT_STORE_BACKEND": "disabled",
           "PYTHONPATH": str(ROOT)}
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT))
    report.update(commit=sha, worktree_dirty=dirty,
        drill_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        limitations=["local synthetic Flow issuer, not deployed Flow",
        "artifact storage disabled; no provider/model calls", "no product fixtures or trigger suppression",
        "partial scenarios; no operation certified fully field-complete"], setup=[])
    if environment is not None:
        environment(env, report)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_fd = os.open(args.report.with_suffix(".server.log"),
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
            "--host", "127.0.0.1", "--port", str(port), "--no-access-log"], cwd=ROOT, env=env,
            stdout=log_fd, stderr=log_fd)
    finally:
        os.close(log_fd)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                                     follow_redirects=False, timeout=20) as client:
            await wait_for_server(client, process)
            document = openapi_document(await client.get("/openapi.json"))
            drill = Drill(client, document, report)
            drill.isolation_metadata = args.isolation_metadata
            await health_cases(drill)
            if scenario is not None:
                await scenario(drill, issuer, env)
                return
            admin, manager, outsider = (issuer.issue(name) for name in ("admin", "manager", "outsider"))
            admin_id = await profile_cases(drill, issuer, admin)
            bootstrap = subprocess.run([sys.executable, "scripts/bootstrap_access_administrator.py",
                "--actor-profile-id", admin_id, "--execute"], env=env, cwd=ROOT,
                capture_output=True, timeout=30)
            if bootstrap.returncode != 0:
                raise ProbeFailure("bootstrap_failed")
            report["setup"].append("documented initial Access Administrator bootstrap CLI")
            manager_body = await drill.call("manager_profile", "GET", "/api/v1/actors/me", token=manager)
            await drill.call("outsider_profile", "GET", "/api/v1/actors/me", token=outsider)
            await project_cases(drill, admin, manager, outsider, manager_body["actor_profile_id"])
            await service_actor_cases(drill, issuer, admin, manager)
    finally:
        stop_server(process, preserving_failure=sys.exc_info()[0] is not None)


def main(*, scenario=None, environment=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolation-metadata", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    report = {"result": "failed", "operations": {}, "cases": []}
    if args.report.resolve().is_relative_to(ROOT.parent):
        raise SystemExit("report must be outside repository")
    descriptor = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as output:
        try:
            if environment is not None:
                asyncio.run(run(args, report, scenario=scenario, environment=environment))
            elif scenario is None:
                asyncio.run(run(args, report))
            else:
                asyncio.run(run(args, report, scenario=scenario))
            report["result"] = ("failed" if any(row["result"] == "failed" for row in report["cases"])
                                else "completed_partial_coverage")
        except Exception as exc:
            report["failure_kind"] = type(exc).__name__
            if isinstance(exc, ProbeFailure):
                report["failure_code"] = str(exc)
        finally:
            json.dump(report, output, indent=2)
            output.write("\n")
    print(report["result"])
    return 0 if report["result"] == "completed_partial_coverage" else 1


if __name__ == "__main__":
    raise SystemExit(main())
