"""Bidirectional authenticated HTTP clients between Workstream and Finance (§2.3, §9, §10, §15).

Uses OAuth2 client_credentials against the configured identity issuer (Keycloak
in hosted deployments; signed RS256/mock transport in local tests). Disables
redirects and proxy env inheritance; never logs secrets or tokens.
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx


class FinanceHttpClientError(RuntimeError):
    """Closed error raised for inter-boundary HTTP failures (never chains secrets)."""

    def __init__(self, code: str, *, status_code: int | None = None, retryable: bool = False) -> None:
        """Handle init for Finance."""
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class OAuthClientCredentialsConfig:
    """Pinned OAuth2 client_credentials configuration for a machine service identity."""

    token_endpoint: str
    client_id: str
    client_secret: str
    scope: str = "workstream:access workstream-api-audience"
    timeout_seconds: float = 10.0


class OAuthClientCredentialsTokenProvider:
    """Caches short-lived OAuth2 access tokens in process memory only."""

    def __init__(
        self,
        config: OAuthClientCredentialsConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Handle init for Finance."""
        self._config = config
        self._transport = transport
        self._token: str | None = None
        self._expires_at: float = 0.0

    async def get_token(self) -> str:
        """Handle get token for Finance."""
        now = time.monotonic()
        if self._token is not None and now < self._expires_at - 15.0:
            return self._token
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._config.timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    self._config.token_endpoint,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self._config.client_id,
                        "client_secret": self._config.client_secret,
                        "scope": self._config.scope,
                    },
                    headers={"Accept": "application/json"},
                )
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinanceHttpClientError("token_endpoint_unavailable", retryable=True) from None
        if response.status_code != 200:
            raise FinanceHttpClientError(
                "token_acquisition_failed",
                status_code=response.status_code,
                retryable=response.status_code >= 500,
            )
        try:
            body = response.json()
            token = body["access_token"]
            expires_in = int(body.get("expires_in", 60))
        except Exception:
            raise FinanceHttpClientError("invalid_token_response", retryable=False) from None
        if not isinstance(token, str) or not token:
            raise FinanceHttpClientError("invalid_token_response", retryable=False)
        self._token = token
        self._expires_at = now + max(15, min(expires_in, 3600))
        return token


def _validate_origin(origin: str) -> str:
    """Handle validate origin for Finance."""
    parsed = urlsplit(origin)
    if parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.query or parsed.fragment:
        raise FinanceHttpClientError("invalid_origin_configuration")
    return origin.rstrip("/")


class WorkstreamToFinanceHttpClient:
    """Workstream compensation-executor HTTP client calling Finance routes (§9, §15.1)."""

    def __init__(
        self,
        *,
        finance_api_origin: str,
        token_provider: OAuthClientCredentialsTokenProvider,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Handle init for Finance."""
        self._base_url = _validate_origin(finance_api_origin)
        self._tokens = token_provider
        self._timeout = timeout_seconds
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Handle request for Finance."""
        token = await self._tokens.get_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                if raw_body is not None:
                    response = await client.request(method, path, content=raw_body, headers=headers)
                else:
                    response = await client.request(method, path, json=json_body, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinanceHttpClientError("finance_http_unavailable", retryable=True) from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinanceHttpClientError(
                "finance_http_retryable", status_code=response.status_code, retryable=True
            )
        try:
            payload = response.json()
        except Exception:
            raise FinanceHttpClientError(
                "finance_http_invalid_json", status_code=response.status_code, retryable=False
            ) from None
        if response.status_code >= 400:
            raise FinanceHttpClientError(
                "finance_http_rejected", status_code=response.status_code, retryable=False
            )
        return response.status_code, payload

    async def admit_obligation(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
        envelope: dict[str, Any],
    ) -> dict[str, Any]:
        """Handle admit obligation for Finance."""
        path = (
            f"/api/v1/finance/workstream/source-instances/"
            f"{quote(str(source_instance_id), safe='')}/obligations/{quote(str(award_id), safe='')}"
        )
        _, payload = await self._request("PUT", path, json_body=envelope)
        return payload

    async def get_obligation_status(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
    ) -> dict[str, Any]:
        """Handle get obligation status for Finance."""
        path = (
            f"/api/v1/finance/workstream/source-instances/"
            f"{quote(str(source_instance_id), safe='')}/obligations/{quote(str(award_id), safe='')}"
        )
        _, payload = await self._request("GET", path)
        return payload

    async def quote_equivalent(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Handle quote equivalent for Finance."""
        _, result = await self._request(
            "POST", "/api/v1/finance/workstream/quotes/equivalent", json_body=payload
        )
        return result


class FinanceToWorkstreamHttpClient:
    """Finance reporter HTTP client calling Workstream §10 compensation routes."""

    def __init__(
        self,
        *,
        workstream_origin: str,
        token_provider: OAuthClientCredentialsTokenProvider,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Handle init for Finance."""
        self._base_url = _validate_origin(workstream_origin)
        self._tokens = token_provider
        self._timeout = timeout_seconds
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Handle request for Finance."""
        token = await self._tokens.get_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                response = await client.request(method, path, json=json_body, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError):
            raise FinanceHttpClientError("workstream_http_unavailable", retryable=True) from None
        if response.status_code >= 500 or response.status_code == 429:
            raise FinanceHttpClientError(
                "workstream_http_retryable", status_code=response.status_code, retryable=True
            )
        try:
            payload = response.json()
        except Exception:
            raise FinanceHttpClientError(
                "workstream_http_invalid_json", status_code=response.status_code, retryable=False
            ) from None
        if response.status_code >= 400:
            raise FinanceHttpClientError(
                "workstream_http_rejected", status_code=response.status_code, retryable=False
            )
        return response.status_code, payload

    async def fetch_source_evidence(self, award_id: UUID) -> dict[str, Any]:
        """GET /api/v1/compensation/awards/{award_id}/finance-evidence (§10.3)."""
        _, payload = await self._request(
            "GET", f"/api/v1/compensation/awards/{quote(str(award_id), safe='')}/finance-evidence"
        )
        return payload

    async def submit_fulfillment_report(self, award_id: UUID, report_body: dict[str, Any]) -> dict[str, Any]:
        """POST /api/v1/compensation/awards/{award_id}/fulfillment-reports (§10.1)."""
        _, payload = await self._request(
            "POST",
            f"/api/v1/compensation/awards/{quote(str(award_id), safe='')}/fulfillment-reports",
            json_body=report_body,
        )
        return payload

    async def lookup_fulfillment_report(
        self, award_id: UUID, external_event_id: UUID
    ) -> dict[str, Any]:
        """GET /api/v1/compensation/awards/{award_id}/fulfillment-reports/{external_event_id} (§10.2)."""
        _, payload = await self._request(
            "GET",
            f"/api/v1/compensation/awards/{quote(str(award_id), safe='')}"
            f"/fulfillment-reports/{quote(str(external_event_id), safe='')}",
        )
        return payload

    async def submit_fulfillment_exception(
        self, award_id: UUID, exception_body: dict[str, Any]
    ) -> dict[str, Any]:
        """POST /api/v1/compensation/awards/{award_id}/fulfillment-exceptions (§10.4)."""
        _, payload = await self._request(
            "POST",
            f"/api/v1/compensation/awards/{quote(str(award_id), safe='')}/fulfillment-exceptions",
            json_body=exception_body,
        )
        return payload
