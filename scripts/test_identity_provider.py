"""Owned Keycloak/PostgreSQL HTTPS integration proof (not Garden/browser UI).

Build deploy/identity/Dockerfile as workstream-keycloak:test first. Run using the
backend environment with PYTHONPATH=.:backend:mcp_server. All accounts, secrets,
containers and networks are fixture-owned and removed, including on failure.
"""
from __future__ import annotations

import asyncio
from functools import partial
import importlib.util
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import tempfile
import time
import unittest
from urllib.error import URLError
from uuid import uuid4

import httpx
import jwt

from app.adapters.auth.flow import FlowAuthVerifier
from app.core.config import Settings
from app.interfaces.auth import AuthVerificationError
from deploy.identity import realm_config
from scripts.identity_protocol_probe import IdentityProtocolProbe, ProviderRejected, LoginRejected
from workstream_mcp.adapters.keycloak import KeycloakCredentials
from workstream_mcp.oauth import IdentityUnavailable, InvalidCredential, OAuthSettings

ROOT = Path(__file__).resolve().parents[1]
POSTGRES = "postgres@sha256:5264710be20f409750ac6dc4e5706dcef929c87e241605463f0f9aefa932a8d9"
SPEC = importlib.util.spec_from_file_location(
    "identity_database_initializer", ROOT / "deploy/hosted/initialize-local-data.py",
)
assert SPEC and SPEC.loader
initializer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(initializer)


def assert_access_deadline(test, claims, received_at, lifespan):
    """Bound signed expiry against receipt time on the same-host Docker fixture.

    Keycloak 26.8.2 TokenManager.initToken reads iat before getTokenExpiration
    reads the clock again. A second boundary can make exp - iat exceed the
    configured lifespan; this does not extend the expiry beyond receipt + TTL.
    """
    test.assertLessEqual(claims["iat"], received_at)
    test.assertGreater(claims["exp"], received_at)
    test.assertLessEqual(claims["exp"], received_at + lifespan)


class TokenDeadlineTests(unittest.TestCase):
    def test_second_boundary_preserves_configured_deadline(self):
        for lifespan in (120, 300):
            with self.subTest(lifespan=lifespan):
                claims = {"iat": 100, "exp": 101 + lifespan}
                # Reproduce the rejected 301/121-second claim difference.
                self.assertGreater(claims["exp"] - claims["iat"], lifespan)
                assert_access_deadline(self, claims, 101, lifespan)

    def test_overlong_expiry_is_rejected(self):
        for lifespan in (120, 300):
            with self.subTest(lifespan=lifespan), self.assertRaises(AssertionError):
                assert_access_deadline(self, {"iat": 100, "exp": 102 + lifespan}, 101, lifespan)

    def test_expired_or_future_issued_claims_are_rejected(self):
        for claims in ({"iat": 100, "exp": 101}, {"iat": 102, "exp": 401}):
            with self.subTest(claims=claims), self.assertRaises(AssertionError):
                assert_access_deadline(self, claims, 101, 300)


class IdentityProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="workstream-keycloak-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.name = "workstream-keycloak-" + uuid4().hex[:12]
        cls.pg = cls.name + "-pg"
        cls.identity = cls.name + "-id"
        cls.bootstrap = cls.name + "-bootstrap"
        cls.docker("network", "create", cls.name)
        cls.addClassCleanup(cls.docker, "network", "rm", cls.name)
        cls.addClassCleanup(cls.cleanup_containers)
        cls.admin_password = secrets.token_urlsafe(24)
        cls.identity_password = secrets.token_hex(32)
        cls.workstream_password = secrets.token_hex(32)
        cls.private("postgres-password", secrets.token_hex(32))
        cls.private("identity-password", cls.identity_password)
        cls.private("bootstrap-password", cls.admin_password)
        cls.private("init.sql", initializer.postgres_initialization_sql(
            cls.workstream_password, cls.identity_password,
        ))
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-keyout", str(cls.root / "key.pem"), "-out", str(cls.root / "cert.pem"),
        ], check=True, capture_output=True, timeout=30)
        (cls.root / "key.pem").chmod(0o444)
        cls.context = ssl.create_default_context(cafile=str(cls.root / "cert.pem"))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.origin = f"https://localhost:{port}"
        cls.probe = IdentityProtocolProbe(cls.origin, cls.context)
        cls.docker(
            "run", "-d", "--name", cls.pg, "--network", cls.name,
            "--network-alias", "postgres", "--memory", "512m", "--cpus", "1",
            "--pids-limit", "128", *cls.mount("postgres-password", "/run/password"),
            *cls.mount("init.sql", "/docker-entrypoint-initdb.d/init.sql"),
            "-e", "POSTGRES_PASSWORD_FILE=/run/password", "-e", "POSTGRES_DB=workstream",
            POSTGRES,
        )
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            result = subprocess.run(["docker", "exec", cls.pg, "pg_isready", "-h", "127.0.0.1"],
                                    capture_output=True, timeout=10)
            if result.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("fixture PostgreSQL failed to become ready")
        runtime = [
            "--network", cls.name,
            "--user", "1000:1000", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--memory", "1536m",
            "--memory-swap", "1536m", "--cpus", "1", "--pids-limit", "256",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m,mode=0700,uid=1000,gid=1000",
            "--tmpfs", "/opt/keycloak/data:rw,noexec,nosuid,nodev,size=128m,mode=0700,uid=1000,gid=1000",
            *cls.mount("identity-password", "/run/db-password"),
            *cls.mount("cert.pem", "/run/cert.pem"), *cls.mount("key.pem", "/run/key.pem"),
            "-e", "KC_DB=postgres", "-e", "KC_DB_URL=jdbc:postgresql://postgres:5432/flow_identity",
            "-e", "KC_DB_USERNAME=flow_identity", "-e", "KC_DB_PASSWORD_FILE=/run/db-password",
            "-e", "KC_DB_POOL_INITIAL_SIZE=1", "-e", "KC_DB_POOL_MIN_SIZE=1",
            "-e", "KC_DB_POOL_MAX_SIZE=10", "-e", f"KC_HOSTNAME={cls.origin}",
            "-e", "KC_HOSTNAME_STRICT=true", "-e", "KC_HOSTNAME_BACKCHANNEL_DYNAMIC=false",
            "-e", "KC_HTTPS_CERTIFICATE_FILE=/run/cert.pem", "-e", "KC_HTTPS_CERTIFICATE_KEY_FILE=/run/key.pem",
            "-e", "KC_CACHE=local",
            "-e", "JAVA_OPTS_KC_HEAP=-XX:MaxRAMPercentage=60 -XX:InitialRAMPercentage=30",
        ]
        image = os.environ.get("WORKSTREAM_TEST_IDENTITY_IMAGE", "workstream-keycloak:test")
        cls.docker(
            "run", "--rm", "--name", cls.bootstrap, *runtime,
            *cls.mount("bootstrap-password", "/run/bootstrap-password"),
            "-e", "KC_BOOTSTRAP_ADMIN_PASSWORD_FILE=/run/bootstrap-password", image,
            "bootstrap-admin", "user", "--optimized", "--username", "fixture-operator",
            "--password:env", "KC_BOOTSTRAP_ADMIN_PASSWORD", "--no-prompt", timeout=390,
        )
        cls.docker(
            "run", "-d", "--name", cls.identity, *runtime,
            "-p", f"127.0.0.1:{port}:8443", image,
        )
        cls.wait_ready()
        cls.operator = cls.probe.request("/realms/master/protocol/openid-connect/token", {
            "grant_type": "password", "client_id": "admin-cli", "username": "fixture-operator",
            "password": cls.admin_password,
        }, form=True)["access_token"]
        cls.probe.request("/admin/realms", realm_config.realm(), token=cls.operator)
        console = cls.probe.request("/admin/realms/flow/clients?clientId=account-console", token=cls.operator)[0]
        cls.probe.request("/admin/realms/flow/clients/" + console["id"],
                          realm_config.account_console_settings(console), token=cls.operator, method="PUT")
        basic = next(scope for scope in cls.probe.request(
            "/admin/realms/flow/client-scopes", token=cls.operator) if scope["name"] == "basic")
        cls.probe.request("/admin/realms/flow/clients/" + console["id"]
                          + "/default-client-scopes/" + basic["id"], token=cls.operator, method="PUT")
        profile = cls.probe.request("/admin/realms/flow/users/profile", token=cls.operator)
        cls.probe.request("/admin/realms/flow/users/profile", realm_config.human_profile(profile),
                          token=cls.operator, method="PUT")

    @classmethod
    def docker(cls, *args, timeout=120):
        result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            # No command, provider log or response body enters a failure report.
            raise RuntimeError(f"fixture Docker operation {args[0]} failed")
        return result.stdout.strip()

    @classmethod
    def cleanup_containers(cls):
        for name in (cls.bootstrap, cls.identity, cls.pg):
            exists = subprocess.run(["docker", "container", "inspect", name],
                                    capture_output=True, timeout=15)
            if exists.returncode == 0:
                cls.docker("rm", "-fv", name)

    @classmethod
    def private(cls, name, value):
        # Container-readable exact bind; the containing host directory is 0700.
        path = cls.root / name
        path.write_text(value + "\n")
        path.chmod(0o444)

    @classmethod
    def mount(cls, name, target):
        return ["--mount", f"type=bind,source={cls.root / name},target={target},readonly"]

    @classmethod
    def wait_ready(cls):
        deadline = time.monotonic() + 360
        while time.monotonic() < deadline:
            try:
                cls.probe.request("/realms/master/.well-known/openid-configuration")
                return
            except (URLError, ProviderRejected, TimeoutError):
                time.sleep(2)
        raise RuntimeError("fixture Keycloak failed to become ready within 360 seconds")

    def setUp(self):
        self.operator = self.probe.request("/realms/master/protocol/openid-connect/token", {
            "grant_type": "password", "client_id": "admin-cli", "username": "fixture-operator",
            "password": self.admin_password,
        }, form=True)["access_token"]

    def test_garden_offline_refresh_survives_browser_logout_but_not_revocation(self):
        self.probe = IdentityProtocolProbe(self.origin, self.context)
        client_id = "garden-fixture-" + secrets.token_hex(4)
        callback = self.origin + "/api/oauth/callback"
        self.probe.request("/admin/realms/flow/clients", realm_config.garden_client(client_id, callback),
                           token=self.operator)
        email, password = "offline-" + secrets.token_hex(4) + "@example.invalid", secrets.token_urlsafe(24)
        self.probe.request("/admin/realms/flow/users", {
            "username": email, "email": email, "emailVerified": True, "enabled": True,
            "firstName": "Offline", "lastName": "Participant",
            "attributes": {"workstream_subject_kind": ["human"]},
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }, token=self.operator)
        user = self.probe.request("/admin/realms/flow/users?username=" + email + "&exact=true",
                                  token=self.operator)[0]
        endpoint = "/realms/flow/protocol/openid-connect/token"
        ordinary = self.probe.request(endpoint, {"grant_type": "password", "client_id": "workstream-api-login",
            "username": email, "password": password, "scope": "workstream:access workstream-api-audience"}, form=True)
        self.assertIn("access_token", ordinary)
        cli_offline = self.probe.login(
            "workstream-cli-login", "workstream-api-audience", email, password,
            scopes="workstream:access workstream-api-audience offline_access",
        )
        self.assertIn("offline_access", cli_offline["scope"].split())
        self.assertGreater(cli_offline["refresh_expires_in"], 0)
        self.assertLessEqual(cli_offline["refresh_expires_in"], 90 * 24 * 60 * 60)
        self.probe.request("/realms/flow/protocol/openid-connect/revoke", {
            "client_id": "workstream-cli-login", "token_type_hint": "refresh_token",
            "token": cli_offline["refresh_token"],
        }, form=True)
        for ordinary_client, audience_scope in (("workstream-mcp-proof", "workstream-mcp-audience"),):
            control = self.probe.login(ordinary_client, audience_scope, email, password)
            self.assertIn("access_token", control)
            try:
                extra = self.probe.login(ordinary_client, audience_scope, email, password,
                    scopes="workstream:access " + audience_scope + " offline_access")
            except ProviderRejected as denied:
                self.assertEqual(denied.status, 400)
            else:
                self.assertNotIn("offline_access", extra["scope"].split())
                self.assertGreater(extra["refresh_expires_in"], 0)
                self.assertLessEqual(extra["refresh_expires_in"], 1800)
        tokens = self.probe.login(client_id, "workstream-mcp-audience", email, password,
                                 scopes="workstream:access workstream-mcp-audience offline_access", callback=callback)
        tokens_received_at = int(time.time())
        keys = self.probe.request("/realms/flow/protocol/openid-connect/certs")["keys"]
        def verify_access(token, received_at):
            key = next(k for k in keys if k["kid"] == jwt.get_unverified_header(token)["kid"])
            claims = jwt.decode(token, jwt.PyJWK.from_dict(key).key,
                algorithms=["RS256"], audience="workstream-mcp", issuer=self.origin + "/realms/flow")
            self.assertEqual(claims["sub"], user["id"])
            self.assertEqual(set(claims["aud"]), {"workstream-mcp", realm_config.MCP_RESOURCE})
            assert_access_deadline(self, claims, received_at, 300)
            self.assertEqual(claims["subject_kind"], "human")
        verify_access(tokens["access_token"], tokens_received_at)
        self.assertGreater(tokens["refresh_expires_in"], 0)
        self.assertLessEqual(tokens["refresh_expires_in"], 90 * 24 * 60 * 60)
        # End every online browser session explicitly rather than calling
        # /users/{id}/logout, which sets user.notBefore to the current second
        # and races with the offline token's iat when the second boundary ticks.
        online_sessions = self.probe.request(
            "/admin/realms/flow/users/" + user["id"] + "/sessions",
            token=self.operator,
        )
        self.assertTrue(online_sessions, "Expected at least one online browser session before logout")
        for session in online_sessions:
            self.probe.request(
                "/admin/realms/flow/sessions/" + session["id"],
                token=self.operator,
                method="DELETE",
            )
        self.assertEqual(
            self.probe.request(
                "/admin/realms/flow/users/" + user["id"] + "/sessions",
                token=self.operator,
            ),
            [],
        )
        renewed = self.probe.request(endpoint, {"grant_type": "refresh_token", "client_id": client_id,
            "refresh_token": tokens["refresh_token"]}, form=True)
        verify_access(renewed["access_token"], int(time.time()))
        self.assertNotEqual(renewed["refresh_token"], tokens["refresh_token"])
        requester = self.probe.request("/admin/realms/flow/clients?clientId=workstream-mcp", token=self.operator)[0]
        secret = self.probe.request("/admin/realms/flow/clients/" + requester["id"] + "/client-secret", token=self.operator)["value"]
        async def exchange_offline_source():
            async with httpx.AsyncClient(verify=self.context, trust_env=False, timeout=10) as http:
                provider = KeycloakCredentials(OAuthSettings(self.origin + "/realms/flow",
                    realm_config.MCP_RESOURCE, self.root / "unused"), http, secret)
                identity = await provider.verify(renewed["access_token"])
                authorization = await provider.exchange(identity)
                received_at = int(time.time())
                token = authorization.removeprefix("Bearer ")
                key = next(k for k in keys if k["kid"] == jwt.get_unverified_header(token)["kid"])
                claims = jwt.decode(token, jwt.PyJWK.from_dict(key).key,
                    algorithms=["RS256"], audience="workstream-api", issuer=self.origin + "/realms/flow")
                self.assertEqual(claims["sub"], user["id"])
                assert_access_deadline(self, claims, received_at, 120)
        asyncio.run(exchange_offline_source())
        current = self.probe.request("/admin/realms/flow", token=self.operator)
        self.assertEqual(current["accessTokenLifespan"], 300)
        for field, value in realm_config.persistent_connection_settings().items():
            self.assertEqual(current[field], value)
        self.probe.request("/realms/flow/protocol/openid-connect/revoke", {
            "client_id": client_id, "token_type_hint": "refresh_token", "token": tokens["refresh_token"],
        }, form=True)
        with self.assertRaises(ProviderRejected) as denied:
            self.probe.request(endpoint, {"grant_type": "refresh_token", "client_id": client_id,
                "refresh_token": renewed["refresh_token"]}, form=True)
        self.assertEqual(denied.exception.status, 400)

    def test_direct_api_password_grant_respects_required_actions_and_scope(self):
        email = "direct-participant@example.invalid"
        temporary, password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.probe.request("/admin/realms/flow/users", {
            "username": "direct-participant", "email": email, "enabled": True,
            "firstName": "Direct", "lastName": "Participant",
            "attributes": {"workstream_subject_kind": ["human"]},
            "credentials": [{"type": "password", "value": temporary, "temporary": True}],
        }, token=self.operator)
        users = self.probe.request("/admin/realms/flow/users?username=direct-participant&exact=true",
                                   token=self.operator)
        self.assertEqual(len(users), 1)
        user_id = users[0]["id"]
        endpoint = "/realms/flow/protocol/openid-connect/token"
        def grant(value):
            return self.probe.request(endpoint, {
                "grant_type": "password", "client_id": "workstream-api-login",
                "username": email, "password": value,
                "scope": "openid workstream:access workstream-api-audience",
            }, form=True)
        with self.assertRaises(ProviderRejected) as denied:
            grant(temporary)
        self.assertEqual(denied.exception.status, 400)
        self.probe.login("workstream-cli-login", "workstream-api-audience", email,
                         temporary, new_password=password)
        with self.assertRaises(ProviderRejected) as denied:
            grant("incorrect-password")
        self.assertEqual(denied.exception.status, 400)
        tokens = grant(password)
        tokens_received_at = int(time.time())
        keys = self.probe.request("/realms/flow/protocol/openid-connect/certs")["keys"]
        def verified(token, received_at):
            key = next(k for k in keys if k["kid"] == jwt.get_unverified_header(token)["kid"])
            claims = jwt.decode(token, jwt.PyJWK.from_dict(key).key,
                algorithms=["RS256"], audience="workstream-api", issuer=self.origin + "/realms/flow")
            self.assertIn(claims["aud"], ("workstream-api", ["workstream-api"]))
            self.assertEqual(claims["sub"], user_id)
            self.assertEqual(claims["azp"], "workstream-api-login")
            self.assertEqual(claims["subject_kind"], "human")
            self.assertEqual(claims["email"], email)
            self.assertEqual(set(claims["scope"].split()), {"openid", "workstream:access"})
            assert_access_deadline(self, claims, received_at, 300)
            return claims
        initial = verified(tokens["access_token"], tokens_received_at)
        renewed = self.probe.request(endpoint, {"grant_type": "refresh_token",
            "client_id": "workstream-api-login", "refresh_token": tokens["refresh_token"]}, form=True)
        self.assertEqual(verified(renewed["access_token"], int(time.time()))["sub"], initial["sub"])
        self.assertNotEqual(renewed["refresh_token"], tokens["refresh_token"])
        with self.assertRaises(ProviderRejected) as denied:
            self.probe.request(endpoint, {"grant_type": "refresh_token",
                "client_id": "workstream-api-login", "refresh_token": tokens["refresh_token"]}, form=True)
        self.assertEqual(denied.exception.status, 400)
        # A fresh grant is used for logout: reuse denial can revoke the prior session.
        final = grant(password)
        self.probe.request("/realms/flow/protocol/openid-connect/logout", {
            "client_id": "workstream-api-login", "refresh_token": final["refresh_token"]}, form=True)
        with self.assertRaises(ProviderRejected) as denied:
            self.probe.request(endpoint, {"grant_type": "refresh_token",
                "client_id": "workstream-api-login", "refresh_token": final["refresh_token"]}, form=True)
        self.assertEqual(denied.exception.status, 400)

    def test_provider_denies_marker_tampering_exchange_widening_and_closed_sessions(self):
        password = secrets.token_urlsafe(24)
        email = "negative-participant@example.invalid"
        self.probe.request("/admin/realms/flow/users", {
            "username": "negative-participant", "email": email, "enabled": True,
            "firstName": "Negative", "lastName": "Participant",
            "requiredActions": ["UPDATE_PROFILE"],
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }, token=self.operator)
        users = self.probe.request("/admin/realms/flow/users?username=negative-participant&exact=true",
                                   token=self.operator)
        self.assertEqual(len(users), 1)
        user_path = "/admin/realms/flow/users/" + users[0]["id"]
        # Reach the actual participant profile form, then attempt both ordinary
        # and attribute-prefixed submissions of the admin-only marker.
        unmarked = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email,
            password, profile_changes={"firstName": "Edited", "lastName": "Participant",
                "email": email, "workstream_subject_kind": ["human", "service"],
                "user.attributes.workstream_subject_kind": ["human", "human"]})
        stored = self.probe.request(user_path, token=self.operator)
        self.assertEqual(stored["firstName"], "Edited")
        self.assertFalse(stored.get("attributes", {}).get("workstream_subject_kind"))
        clients = self.probe.request("/admin/realms/flow/clients", token=self.operator)
        client = next(c for c in clients if c["clientId"] == "workstream-mcp")
        secret = self.probe.request(f"/admin/realms/flow/clients/{client['id']}/client-secret",
                                    token=self.operator)["value"]
        keys = self.probe.request("/realms/flow/protocol/openid-connect/certs")["keys"]

        def claims(token, audience):
            key = next(k for k in keys if k["kid"] == jwt.get_unverified_header(token)["kid"])
            return jwt.decode(token, jwt.PyJWK.from_dict(key).key, algorithms=["RS256"],
                              audience=audience, issuer=self.origin + "/realms/flow")

        self.assertNotIn("subject_kind", claims(unmarked["access_token"], realm_config.MCP_RESOURCE))

        def exchange(source, *, authentication=("workstream-mcp", secret), **overrides):
            data = {"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "subject_token": source, "audience": "workstream-api",
                "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "scope": "workstream:access", **overrides}
            with httpx.Client(verify=self.context, trust_env=False, timeout=15) as http:
                response = http.post(self.origin + "/realms/flow/protocol/openid-connect/token",
                                     data=data, auth=authentication)
            body = response.json()
            return response.status_code, body

        def denied(status, body):
            self.assertIn(status, (400, 401, 403))
            self.assertFalse(any(name in body for name in ("access_token", "refresh_token", "id_token")),
                             "denied provider operation returned credentials")

        denied(*exchange(unmarked["access_token"]))
        def update_user(changes):
            current = self.probe.request(user_path, token=self.operator)
            current.update(changes)
            self.probe.request(user_path, current, token=self.operator, method="PUT")

        update_user({"attributes": {"workstream_subject_kind": ["human"]}})
        human = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
        status, result = exchange(human["access_token"])
        received_at = int(time.time())
        self.assertEqual(status, 200)
        actual = claims(result["access_token"], "workstream-api")
        source = claims(human["access_token"], realm_config.MCP_RESOURCE)
        self.assertEqual(actual["sub"], source["sub"])
        self.assertLessEqual(actual["exp"], source["exp"])
        assert_access_deadline(self, actual, received_at, 120)
        self.assertNotIn("refresh_token", result)
        denied(*exchange(human["access_token"], authentication=("workstream-mcp", "wrong-secret")))
        denied(*exchange(human["access_token"], authentication=None, client_id="workstream-mcp"))
        denied(*exchange(human["access_token"], authentication=None, client_id="workstream-mcp-proof"))
        direct_source = self.probe.login("workstream-cli-login", "workstream-api-audience", email, password)
        denied(*exchange(direct_source["access_token"]))  # requester absent from source audience
        for invalid in ("not-a-token", human["access_token"][:-12] + "tampered0000", human["id_token"]):
            denied(*exchange(invalid))
        missing_scope = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password,
            scopes="openid workstream-mcp-audience")
        missing_claims = claims(missing_scope["access_token"], realm_config.MCP_RESOURCE)
        self.assertEqual(missing_claims["sub"], source["sub"])
        self.assertEqual(missing_claims["subject_kind"], "human")
        self.assertNotIn("workstream:access", missing_claims["scope"].split())
        denied(*exchange(missing_scope["access_token"]))
        # An assigned, valid scope is required here: an unknown scope can be
        # rejected before the actual assertion-grant downscope policy runs.
        extra_scope = "fixture-extra-permission"
        self.probe.request("/admin/realms/flow/client-scopes",
            realm_config.client_scope(extra_scope, [], include_in_token_scope=True), token=self.operator)
        scopes = self.probe.request("/admin/realms/flow/client-scopes", token=self.operator)
        scope_id = next(scope["id"] for scope in scopes if scope["name"] == extra_scope)
        scope_path = f"/admin/realms/flow/clients/{client['id']}/optional-client-scopes/{scope_id}"
        profiles, _ = realm_config.exchange_policy()
        try:
            self.probe.request(scope_path, {}, token=self.operator, method="PUT")
            self.assertNotIn(extra_scope, source["scope"].split())
            requested_scope = "workstream:access " + extra_scope
            denied(*exchange(human["access_token"], scope=requested_scope))
            without_downscope = json.loads(json.dumps(profiles))
            without_downscope["profiles"][0]["executors"] = [
                executor for executor in without_downscope["profiles"][0]["executors"]
                if executor["executor"] != "downscope-assertion-grant-enforcer"
            ]
            try:
                self.probe.request("/admin/realms/flow/client-policies/profiles", without_downscope,
                                   token=self.operator, method="PUT")
                widened_status, widened = exchange(human["access_token"], scope=requested_scope)
                self.assertEqual(widened_status, 200, "counterexample did not reach downscope guard")
                self.assertIn(extra_scope, claims(widened["access_token"], "workstream-api")["scope"].split())
            finally:
                self.probe.request("/admin/realms/flow/client-policies/profiles", profiles,
                                   token=self.operator, method="PUT")
            denied(*exchange(human["access_token"], scope=requested_scope))
        finally:
            self.probe.request(scope_path, token=self.operator, method="DELETE")
            self.probe.request("/admin/realms/flow/client-scopes/" + scope_id,
                               token=self.operator, method="DELETE")
        # A fresh five-minute source cannot discriminate the source-expiry
        # ceiling from the exchange client's independent two-minute limit.
        source_client = next(c for c in clients if c["clientId"] == "workstream-mcp-proof")
        source_path = f"/admin/realms/flow/clients/{source_client['id']}"
        original_client = self.probe.request(source_path, token=self.operator)
        short_client = json.loads(json.dumps(original_client))
        short_client.setdefault("attributes", {})["access.token.lifespan"] = "60"
        try:
            self.probe.request(source_path, short_client, token=self.operator, method="PUT")
            short_login = self.probe.login(
                "workstream-mcp-proof", "workstream-mcp-audience", email, password,
            )
            short_source = claims(short_login["access_token"], realm_config.MCP_RESOURCE)
            self.assertGreater(short_source["exp"] - time.time(), 0)
            self.assertLess(short_source["exp"] - time.time(), 120)
            short_status, short_result = exchange(short_login["access_token"])
            self.assertEqual(short_status, 200)
            short_actual = claims(short_result["access_token"], "workstream-api")
            self.assertEqual(short_actual["sub"], short_source["sub"])
            self.assertLessEqual(short_actual["exp"], short_source["exp"])
            self.assertNotIn("refresh_token", short_result)
        finally:
            self.probe.request(source_path, original_client, token=self.operator, method="PUT")
        expiring_client = json.loads(json.dumps(original_client))
        expiring_client.setdefault("attributes", {}).update({
            "access.token.lifespan": "2", "client.session.max.lifespan": "2",
        })
        try:
            self.probe.request(source_path, expiring_client, token=self.operator, method="PUT")
            expiring = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
            time.sleep(3)
            denied(*exchange(expiring["access_token"]))
            with self.assertRaises(ProviderRejected) as expired_session:
                self.probe.request("/realms/flow/protocol/openid-connect/token", {
                    "grant_type": "refresh_token", "client_id": "workstream-mcp-proof",
                    "refresh_token": expiring["refresh_token"],
                }, form=True)
            self.assertEqual(expired_session.exception.status, 400)
        finally:
            # Keycloak merges the attributes map. Explicitly remove this
            # fixture-only override instead of leaving a two-second session
            # limit on the shared browser client for subsequent tests.
            restored_client = json.loads(json.dumps(original_client))
            restored_client.setdefault("attributes", {})["client.session.max.lifespan"] = (
                original_client.get("attributes", {}).get("client.session.max.lifespan")
            )
            self.probe.request(source_path, restored_client, token=self.operator, method="PUT")
            persisted_client = self.probe.request(source_path, token=self.operator)
            self.assertEqual(persisted_client.get("attributes", {}).get("client.session.max.lifespan"),
                             original_client.get("attributes", {}).get("client.session.max.lifespan"))
        for override in (
            {"audience": "workstream-mcp"}, {"scope": "workstream:access workstream:admin"},
            {"requested_token_type": "urn:ietf:params:oauth:token-type:refresh_token"},
        ):
            denied(*exchange(human["access_token"], **override))

        # A fixture-only service client produces a real provider-signed,
        # nonhuman source with the same requested audience and scope.
        service = realm_config.restricted_client("negative-service")
        service.update(serviceAccountsEnabled=True,
            defaultClientScopes=["basic", "workstream:access", "workstream-mcp-audience"],
            protocolMappers=[realm_config.claim_mapper("service-kind", "oidc-hardcoded-claim-mapper", {
                "claim.name": "subject_kind", "claim.value": "service", "jsonType.label": "String",
            })])
        self.probe.request("/admin/realms/flow/clients", service, token=self.operator)
        clients = self.probe.request("/admin/realms/flow/clients", token=self.operator)
        service_id = next(c["id"] for c in clients if c["clientId"] == "negative-service")
        service_secret = self.probe.request(
            f"/admin/realms/flow/clients/{service_id}/client-secret", token=self.operator)["value"]
        service_token = self.probe.request("/realms/flow/protocol/openid-connect/token", {
            "grant_type": "client_credentials", "client_id": "negative-service",
            "client_secret": service_secret,
        }, form=True)["access_token"]
        self.assertEqual(claims(service_token, realm_config.MCP_RESOURCE)["subject_kind"], "service")
        denied(*exchange(service_token))
        # Prove the actual claim guard is discriminating, not an unrelated
        # client/audience rejection: temporarily remove only that executor in
        # this owned provider, then restore it before any subsequent assertion.
        profiles, _ = realm_config.exchange_policy()
        without_claim = json.loads(json.dumps(profiles))
        without_claim["profiles"][0]["executors"] = [
            e for e in without_claim["profiles"][0]["executors"]
            if e["executor"] != "jwt-claim-enforcer"
        ]
        try:
            self.probe.request("/admin/realms/flow/client-policies/profiles", without_claim,
                               token=self.operator, method="PUT")
            status, mutant = exchange(service_token)
            self.assertEqual(status, 200, "counterexample did not reach the removed claim guard")
            self.assertTrue(isinstance(mutant.get("access_token"), str))
        finally:
            self.probe.request("/admin/realms/flow/client-policies/profiles", profiles,
                               token=self.operator, method="PUT")
        denied(*exchange(service_token))

        # Terminate this exact user's sessions, not other fixture users.
        self.probe.request(user_path + "/logout", {}, token=self.operator)
        with self.assertRaises(ProviderRejected) as rejected:
            self.probe.request("/realms/flow/protocol/openid-connect/token", {
                "grant_type": "refresh_token", "client_id": "workstream-mcp-proof",
                "refresh_token": human["refresh_token"],
            }, form=True)
        self.assertEqual(rejected.exception.status, 400)
        renewed = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
        update_user({"enabled": False})
        with self.assertRaises(LoginRejected):
            self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
        with self.assertRaises(ProviderRejected) as rejected:
            self.probe.request("/realms/flow/protocol/openid-connect/token", {
                "grant_type": "refresh_token", "client_id": "workstream-mcp-proof",
                "refresh_token": renewed["refresh_token"],
            }, form=True)
        self.assertEqual(rejected.exception.status, 400)
        update_user({"enabled": True})
        restored = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
        self.assertEqual(claims(restored["access_token"], realm_config.MCP_RESOURCE)["sub"], source["sub"])

    def test_authorization_code_requires_exact_verifier_callback_and_single_redemption(self):
        password = secrets.token_urlsafe(24)
        email = "code-binding@example.invalid"
        self.probe.request("/admin/realms/flow/users", {
            "username": "code-binding", "email": email, "enabled": True,
            "firstName": "Code", "lastName": "Binding",
            "attributes": {"workstream_subject_kind": ["human"]},
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }, token=self.operator)
        endpoint = "/realms/flow/protocol/openid-connect/token"
        def code():
            return self.probe.authorization_code(
                "workstream-cli-login", "workstream-api-audience", email, password,
            )
        valid = code()
        self.assertIn("access_token", self.probe.request(endpoint, valid, form=True))
        with self.assertRaises(ProviderRejected) as replay:
            self.probe.request(endpoint, valid, form=True)
        self.assertEqual(replay.exception.status, 400)
        for changed in ("wrong_verifier", "missing_verifier", "wrong_callback"):
            with self.subTest(changed=changed):
                form = code()
                if changed == "wrong_verifier":
                    form["code_verifier"] = secrets.token_urlsafe(48)
                elif changed == "missing_verifier":
                    del form["code_verifier"]
                else:
                    form["redirect_uri"] = "http://127.0.0.1:17843/foreign"
                with self.assertRaises(ProviderRejected) as rejected:
                    self.probe.request(endpoint, form, form=True)
                self.assertEqual(rejected.exception.status, 400)

    def test_signing_rotation_unexpected_audience_and_provider_outage(self):
        email, password = "rotation@example.invalid", secrets.token_urlsafe(24)
        self.probe.request("/admin/realms/flow/users", {
            "username": "rotation", "email": email, "enabled": True,
            "firstName": "Rotation", "lastName": "Participant",
            "attributes": {"workstream_subject_kind": ["human"]},
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }, token=self.operator)
        source = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
        clients = self.probe.request("/admin/realms/flow/clients", token=self.operator)
        requester = next(c for c in clients if c["clientId"] == "workstream-mcp")
        browser = next(c for c in clients if c["clientId"] == "workstream-mcp-proof")
        secret = self.probe.request(f"/admin/realms/flow/clients/{requester['id']}/client-secret", token=self.operator)["value"]
        browser_path = f"/admin/realms/flow/clients/{browser['id']}"
        original = self.probe.request(browser_path, token=self.operator)
        original.setdefault("protocolMappers", [])
        changed = json.loads(json.dumps(original))
        changed.setdefault("protocolMappers", []).append(
            realm_config.audience_mapper("unexpected-fixture-audience", resource="https://foreign.example"))
        try:
            self.probe.request(browser_path, changed, token=self.operator, method="PUT")
            extra = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
        finally:
            self.probe.request(browser_path, original, token=self.operator, method="PUT")
            restored = self.probe.request(browser_path, token=self.operator)
            self.assertFalse(any(mapper.get("name") == "unexpected-fixture-audience"
                                 for mapper in restored.get("protocolMappers", [])))
        realm = self.probe.request("/admin/realms/flow", token=self.operator)
        component = {"name": "rotation-fixture", "parentId": realm["id"],
            "providerId": "rsa-generated", "providerType": "org.keycloak.keys.KeyProvider",
            "config": {"priority": ["200"], "enabled": ["true"], "active": ["true"],
                       "algorithm": ["RS256"], "keySize": ["2048"]}}
        component_id = None
        async def boundary():
            nonlocal component_id
            async with httpx.AsyncClient(verify=self.context, trust_env=False, timeout=5) as http:
                provider = KeycloakCredentials(OAuthSettings(self.origin + "/realms/flow",
                    realm_config.MCP_RESOURCE, self.root / "unused"), http, secret)
                # Populate the actual adapter cache before the provider rotates,
                # so accepting the new kid must refresh that cached key set.
                old_identity = await provider.verify(source["access_token"])
                self.probe.request("/admin/realms/flow/components", component, token=self.operator)
                components = self.probe.request("/admin/realms/flow/components", token=self.operator)
                component_id = next(c["id"] for c in components if c.get("name") == "rotation-fixture")
                rotated = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, password)
                self.assertNotEqual(jwt.get_unverified_header(source["access_token"])["kid"],
                                    jwt.get_unverified_header(rotated["access_token"])["kid"])
                # Respect the adapter's existing five-second unknown-kid
                # refresh throttle instead of changing production timing.
                await asyncio.sleep(5.1)
                new_identity = await provider.verify(rotated["access_token"])
                self.assertEqual(old_identity.subject, new_identity.subject)
                with self.assertRaises(InvalidCredential):
                    await provider.verify(extra["access_token"])
                await provider.exchange(new_identity)
                self.docker("stop", self.identity)
                try:
                    self.assertEqual((await provider.verify(source["access_token"])).subject, old_identity.subject)
                    with self.assertRaises(IdentityUnavailable):
                        await provider.exchange(new_identity)
                    with self.assertRaises(URLError):
                        self.probe.request("/realms/flow/protocol/openid-connect/token", {
                            "grant_type": "refresh_token", "client_id": "workstream-mcp-proof",
                            "refresh_token": rotated["refresh_token"],
                        }, form=True)
                finally:
                    self.docker("start", self.identity)
                    self.wait_ready()
                self.assertEqual((await provider.verify(rotated["access_token"])).subject, new_identity.subject)
                await provider.exchange(new_identity)
        try:
            asyncio.run(boundary())
        finally:
            if component_id is not None:
                # Restart can outlive the short master-admin access token.
                # Authenticate cleanup freshly; keep provider expiry unchanged.
                self.operator = self.probe.request("/realms/master/protocol/openid-connect/token", {
                    "grant_type": "password", "client_id": "admin-cli", "username": "fixture-operator",
                    "password": self.admin_password,
                }, form=True)["access_token"]
                self.probe.request("/admin/realms/flow/components/" + component_id,
                                   token=self.operator, method="DELETE")

    def test_real_login_exchange_renewal_restart_and_database_isolation(self):
        container = json.loads(self.docker("inspect", self.identity))[0]
        self.assertFalse(any(value.startswith("KC_BOOTSTRAP_ADMIN") for value in container["Config"]["Env"]))
        self.assertFalse(any(mount["Destination"] == "/run/bootstrap-password" for mount in container["Mounts"]))
        password = secrets.token_urlsafe(24)
        email = "participant@example.invalid"
        self.probe.request("/admin/realms/flow/users", {
            "username": "participant", "email": email, "enabled": True,
            "firstName": "Test", "lastName": "Participant", "emailVerified": False,
            "attributes": {"workstream_subject_kind": ["human"]},
            "credentials": [{"type": "password", "value": password, "temporary": True}],
        }, token=self.operator)
        replacement = secrets.token_urlsafe(24)
        direct = self.probe.login("workstream-cli-login", "workstream-api-audience", email,
                                  password, new_password=replacement)
        mcp = self.probe.login("workstream-mcp-proof", "workstream-mcp-audience", email, replacement,
                              scopes="workstream:access workstream-mcp-audience")
        clients = self.probe.request("/admin/realms/flow/clients", token=self.operator)
        client = next(c for c in clients if c["clientId"] == "workstream-mcp")
        secret = self.probe.request(f"/admin/realms/flow/clients/{client['id']}/client-secret",
                                    token=self.operator)["value"]

        async def boundaries(source_token=mcp["access_token"]):
            settings = Settings(_env_file=None, environment="test", auth_provider="flow",
                flow_auth_local_hmac_secret=None, token_issuer=self.origin + "/realms/flow",
                token_audience="workstream-api", token_algorithms="RS256",
                token_jwks_url=self.origin + "/realms/flow/protocol/openid-connect/certs",
                token_clock_skew_seconds=0, token_introspection_mode="disabled",
                token_introspection_disabled_reason="Bounded tokens; live Workstream authority checks")
            verifier = FlowAuthVerifier(settings, jwks_client_factory=partial(httpx.AsyncClient, verify=self.context))
            async with httpx.AsyncClient(verify=self.context, trust_env=False, timeout=10) as http:
                provider = KeycloakCredentials(OAuthSettings(self.origin + "/realms/flow",
                    realm_config.MCP_RESOURCE, self.root / "unused"), http, secret)
                identity = await provider.verify(source_token)
                exchanged = await provider.exchange(identity)
                direct_facts = (await verifier.verify(direct["access_token"])).token
                facts = (await verifier.verify(exchanged[7:])).token
                self.assertEqual((facts.subject, facts.email, facts.subject_kind),
                                 (direct_facts.subject, email, "human"))
                self.assertEqual(facts.audience, ("workstream-api",))
                self.assertLessEqual(facts.expires_at, identity.expires_at)
                self.assertLessEqual(facts.expires_at - facts.issued_at, 120)
                with self.assertRaises(InvalidCredential):
                    await provider.verify(direct["access_token"])
                with self.assertRaises(AuthVerificationError):
                    await verifier.verify(mcp["access_token"])
                return identity.subject

        subject = asyncio.run(boundaries())
        refreshed = self.probe.request("/realms/flow/protocol/openid-connect/token", {
            "grant_type": "refresh_token", "client_id": "workstream-mcp-proof",
            "refresh_token": mcp["refresh_token"],
            "scope": mcp["scope"], "resource": realm_config.MCP_RESOURCE,
        }, form=True)
        self.assertNotEqual(refreshed["refresh_token"], mcp["refresh_token"])
        self.assertEqual(asyncio.run(boundaries(refreshed["access_token"])), subject)
        with self.assertRaises(ProviderRejected) as denied:
            self.probe.request("/realms/flow/protocol/openid-connect/token", {
                "grant_type": "refresh_token", "client_id": "workstream-mcp-proof",
                "refresh_token": mcp["refresh_token"],
            }, form=True)
        self.assertEqual(denied.exception.status, 400)
        keys = self.probe.request("/realms/flow/protocol/openid-connect/certs")
        self.docker("restart", self.identity)
        self.wait_ready()
        restarted_keys = self.probe.request("/realms/flow/protocol/openid-connect/certs")
        self.assertEqual(sorted(restarted_keys["keys"], key=lambda key: key["kid"]),
                         sorted(keys["keys"], key=lambda key: key["kid"]))
        persisted = self.probe.login("workstream-cli-login", "workstream-api-audience", email, replacement)
        # Verify the restarted provider signature and subject independently.
        raw = persisted["access_token"]
        key = next(k for k in keys["keys"] if k["kid"] == jwt.get_unverified_header(raw)["kid"])
        claims = jwt.decode(raw, jwt.PyJWK.from_dict(key).key, algorithms=["RS256"],
                            audience="workstream-api", issuer=self.origin + "/realms/flow")
        self.assertEqual(claims["sub"], subject)
        # Real privilege checks against production initialization SQL, not string matching.
        facts = self.docker("exec", self.pg, "psql", "-U", "postgres", "-d", "workstream", "-Atc",
            "SELECT has_database_privilege('workstream','flow_identity','CONNECT'), "
            "has_database_privilege('flow_identity','workstream','CONNECT'), "
            "has_database_privilege('workstream','workstream','CONNECT'), "
            "has_database_privilege('flow_identity','flow_identity','CONNECT');")
        self.assertEqual(facts, "f|f|t|t")


if __name__ == "__main__":
    unittest.main()
