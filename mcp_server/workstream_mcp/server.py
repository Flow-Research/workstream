from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, PaginatedRequestParams
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from workstream_mcp.auth import CredentialError, request_bearer, request_correlation_id
from workstream_mcp.config import Settings
from workstream_mcp.errors import adapter_failure
from workstream_mcp.http_gateway import WorkstreamGateway, create_http_client
from workstream_mcp.oauth import IdentityUnavailable, InvalidCredential, McpCredentials, McpIdentity
from workstream_mcp.oauth_composition import create_credentials
from workstream_mcp.schemas import (
    authorization_context_output_schema,
    profile_output_schema,
    profile_update_output_schema,
)
from workstream_mcp.tools import (
    access_reads,
    actor_lifecycle,
    admin_grants,
    checker_artifacts,
    contribution_policies,
    finance,
    guide_lifecycle,
    guides,
    policies,
    project_grants,
    projects,
    reviews,
    task_execution,
    task_operations,
    workspace_reads,
)
from workstream_mcp.tools.context import (
    TOOL_NAME as AUTHORIZATION_CONTEXT_TOOL_NAME,
)
from workstream_mcp.tools.context import (
    definition as context_definition,
)
from workstream_mcp.tools.context import (
    invoke as invoke_context,
)
from workstream_mcp.tools.profile import (
    PROFILE_GET_TOOL_NAME,
    PROFILE_UPDATE_TOOL_NAME,
    get_definition,
    invoke_get,
    invoke_update,
    update_definition,
)

SERVER_NAME = "workstream-mcp"


class IngressLimitError(Exception):
    """Base: the inbound request exceeded an ingress budget."""

    status_code: int = 400


class IngressTimeoutError(IngressLimitError):
    """The inbound request exceeded its elapsed-time budget."""

    status_code: int = 408


class IngressPayloadTooLargeError(IngressLimitError):
    """The inbound request body exceeded max_request_bytes."""

    status_code: int = 413


class IngressFrameLimitError(IngressLimitError):
    """The inbound request exceeded max_request_frames."""

    status_code: int = 400


class _McpPrivacyFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover
        if record.name == "mcp" or record.name.startswith("mcp."):
            if record.levelno >= logging.WARNING:
                record.msg = "MCP request processing failed"
                record.args = ()
                record.exc_info = None
                record.exc_text = None
        return True


def _install_sdk_log_filter() -> None:
    filter_ = _McpPrivacyFilter()
    handlers = logging.getLogger().handlers + logging.getLogger("uvicorn.error").handlers
    for handler in handlers:
        if not any(isinstance(item, _McpPrivacyFilter) for item in handler.filters):
            handler.addFilter(filter_)

    loggers = [logging.getLogger("mcp")]
    for name, logger in logging.root.manager.loggerDict.items():
        if isinstance(logger, logging.Logger) and name.startswith("mcp."):
            loggers.append(logger)

    for logger in loggers:
        if not any(isinstance(item, _McpPrivacyFilter) for item in logger.filters):
            logger.addFilter(filter_)


def create_app(settings: Settings) -> Starlette:
    _install_sdk_log_filter()
    profile_output_schema()
    profile_update_output_schema()
    authorization_context_output_schema()
    access_definitions = access_reads.definitions()
    admin_grant_definitions = admin_grants.definitions()
    actor_lifecycle_definitions = actor_lifecycle.definitions()
    project_definitions = projects.definitions()
    project_grant_definitions = project_grants.definitions()
    guide_definitions = guides.definitions()
    policy_definitions = policies.definitions()
    workspace_read_definitions = workspace_reads.definitions()
    contribution_policy_definitions = contribution_policies.definitions()
    guide_lifecycle_definitions = guide_lifecycle.definitions()
    checker_artifact_definitions = checker_artifacts.definitions()
    task_execution_definitions = task_execution.definitions()
    task_operation_definitions = task_operations.definitions()
    review_definitions = reviews.definitions()
    finance_definitions = finance.definitions()
    gateway: WorkstreamGateway | None = None
    credentials: McpCredentials | None = None
    metadata_url = str(build_resource_metadata_url(AnyHttpUrl(settings.oauth.resource)))

    async def list_tools(
        request: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(
            tools=[
                get_definition(),
                update_definition(),
                context_definition(),
                *access_definitions[:3],
                *admin_grant_definitions,
                *actor_lifecycle_definitions,
                *access_definitions[3:],
                *project_definitions,
                *project_grant_definitions,
                *guide_definitions,
                *policy_definitions,
                *workspace_read_definitions,
                *contribution_policy_definitions,
                *guide_lifecycle_definitions,
                *checker_artifact_definitions,
                *task_execution_definitions,
                *task_operation_definitions,
                *review_definitions,
                *finance_definitions,
            ]
        )

    async def call_tool(
        request: ServerRequestContext[Any], params: CallToolRequestParams
    ) -> CallToolResult:
        if params.name not in {
            PROFILE_GET_TOOL_NAME,
            PROFILE_UPDATE_TOOL_NAME,
            AUTHORIZATION_CONTEXT_TOOL_NAME,
            *access_reads.TOOL_NAMES,
            *admin_grants.TOOL_NAMES,
            *actor_lifecycle.TOOL_NAMES,
            *projects.TOOL_NAMES,
            *project_grants.TOOL_NAMES,
            *guides.TOOL_NAMES,
            *policies.TOOL_NAMES,
            *workspace_reads.TOOL_NAMES,
            *contribution_policies.TOOL_NAMES,
            *guide_lifecycle.TOOL_NAMES,
            *checker_artifacts.TOOL_NAMES,
            *task_execution.TOOL_NAMES,
            *task_operations.TOOL_NAMES,
            *reviews.TOOL_NAMES,
            *finance.TOOL_NAMES,
        }:
            return adapter_failure("unknown_tool", status=404)
        arguments = params.arguments if params.arguments is not None else {}
        if not isinstance(arguments, dict):
            return adapter_failure("invalid_tool_input", status=400)
        if params.name == PROFILE_GET_TOOL_NAME and arguments != {}:
            return adapter_failure("invalid_tool_input", status=400)
        http_request = request.request
        if http_request is None:
            return adapter_failure("missing_request_context", status=401)
        identity = http_request.scope.get("workstream.identity")
        if not isinstance(identity, McpIdentity):
            return adapter_failure("invalid_credentials", status=401)
        if gateway is None or credentials is None:
            return adapter_failure("adapter_unavailable", status=503)
        try:
            bearer = await credentials.exchange(identity)
        except InvalidCredential:
            return adapter_failure("invalid_credentials", status=401)
        except IdentityUnavailable:
            return adapter_failure("identity_unavailable", status=503)
        correlation_id = request_correlation_id(http_request.headers)
        if params.name == PROFILE_GET_TOOL_NAME:
            return await invoke_get(gateway, bearer, correlation_id)
        if params.name == PROFILE_UPDATE_TOOL_NAME:
            return await invoke_update(gateway, bearer, correlation_id, arguments)
        if params.name in access_reads.TOOL_NAMES:
            return await access_reads.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in admin_grants.TOOL_NAMES:
            return await admin_grants.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in actor_lifecycle.TOOL_NAMES:
            return await actor_lifecycle.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in projects.TOOL_NAMES:
            return await projects.invoke(gateway, params.name, bearer, correlation_id, arguments)
        if params.name in project_grants.TOOL_NAMES:
            return await project_grants.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in guides.TOOL_NAMES:
            return await guides.invoke(gateway, params.name, bearer, correlation_id, arguments)
        if params.name in policies.TOOL_NAMES:
            return await policies.invoke(gateway, params.name, bearer, correlation_id, arguments)
        if params.name in workspace_reads.TOOL_NAMES:
            return await workspace_reads.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in contribution_policies.TOOL_NAMES:
            return await contribution_policies.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in guide_lifecycle.TOOL_NAMES:
            return await guide_lifecycle.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in checker_artifacts.TOOL_NAMES:
            return await checker_artifacts.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in task_execution.TOOL_NAMES:
            return await task_execution.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in task_operations.TOOL_NAMES:
            return await task_operations.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in reviews.TOOL_NAMES:
            return await reviews.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        if params.name in finance.TOOL_NAMES:
            return await finance.invoke(
                gateway, params.name, bearer, correlation_id, arguments
            )
        return await invoke_context(gateway, bearer, correlation_id, arguments)

    server: Server[Any] = Server(
        SERVER_NAME,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )

    manager = StreamableHTTPSessionManager(
        server,
        stateless=True,
        json_response=True,
        max_request_body_size=settings.max_request_bytes,
        security_settings=TransportSecuritySettings(
            allowed_hosts=list(settings.allowed_hosts),
            allowed_origins=[],
        ),
    )

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        nonlocal gateway, credentials
        async with (
            create_credentials(settings.oauth) as provider,
            create_http_client(settings) as client,
            manager.run(),
        ):
            credentials = provider
            gateway = WorkstreamGateway(settings, client)
            try:
                yield
            finally:
                gateway = None
                credentials = None

    class Endpoint:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            raw_headers = scope.get("headers", [])
            if any(key.lower() == b"origin" for key, _ in raw_headers):
                await JSONResponse(
                    {"error": "origin_not_allowed"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return
            header_size = sum(len(key) + len(value) for key, value in raw_headers)
            if header_size > settings.max_header_bytes:
                await JSONResponse(
                    {"error": "headers_too_large"},
                    status_code=431,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return
            content_lengths = [
                value for key, value in raw_headers if key.lower() == b"content-length"
            ]
            if len(content_lengths) > 1:  # pragma: no cover
                await JSONResponse(
                    {"error": "invalid_content_length"},
                    status_code=400,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return
            if content_lengths:
                try:
                    declared_length = int(content_lengths[0])
                except ValueError:
                    declared_length = -1
                if declared_length < 0 or declared_length > settings.max_request_bytes:
                    await JSONResponse(
                        {"error": "request_too_large"},
                        status_code=413,
                        headers={"Cache-Control": "no-store"},
                    )(scope, receive, send)
                    return

            try:
                if credentials is None:
                    raise IdentityUnavailable
                bearer = request_bearer(Headers(scope=scope))
                scope["workstream.identity"] = await credentials.verify(bearer[7:])
            except (CredentialError, InvalidCredential):
                await JSONResponse(
                    {"error": "invalid_token"},
                    status_code=401,
                    headers={
                        "Cache-Control": "no-store",
                        "WWW-Authenticate": f'Bearer resource_metadata="{metadata_url}"',
                    },
                )(scope, receive, send)
                return
            except IdentityUnavailable:
                await JSONResponse(
                    {"error": "identity_unavailable"},
                    status_code=503,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
                return

            loop = asyncio.get_running_loop()
            deadline = loop.time() + settings.ingress_timeout_seconds
            request_frames = 0
            request_bytes = 0
            response_started = False

            # Bounded queue prevents uncontrolled memory consumption during streaming
            receive_queue: asyncio.Queue[Message] = asyncio.Queue(maxsize=2)
            disconnect_event = asyncio.Event()

            limit_error: IngressLimitError | None = None

            async def pump_receive() -> None:
                nonlocal request_frames, request_bytes, limit_error
                while True:
                    try:
                        msg = await receive()
                    except BaseException:
                        break
                    if msg.get("type") == "http.request":
                        request_frames += 1
                        request_bytes += len(msg.get("body", b""))
                        if request_bytes > settings.max_request_bytes:
                            limit_error = IngressPayloadTooLargeError()
                        elif request_frames > settings.max_request_frames:
                            limit_error = IngressFrameLimitError()
                        if limit_error is not None:
                            # Unblock bounded_receive to raise the limit error
                            try:
                                receive_queue.put_nowait({"type": "http.disconnect"})
                            except asyncio.QueueFull:
                                pass
                            break
                    await receive_queue.put(msg)
                    if msg.get("type") == "http.disconnect":
                        disconnect_event.set()
                        break

            pump_task = asyncio.create_task(pump_receive())

            async def bounded_receive() -> Message:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise IngressTimeoutError
                try:
                    message = await asyncio.wait_for(receive_queue.get(), timeout=remaining)
                except TimeoutError as exc:
                    raise IngressTimeoutError from exc
                if limit_error is not None:
                    raise limit_error
                return message

            async def no_store_send(message: Message) -> None:
                nonlocal response_started
                if message["type"] == "http.response.start":
                    response_started = True
                    headers = message.setdefault("headers", [])
                    headers[:] = [item for item in headers if item[0].lower() != b"cache-control"]
                    headers.append((b"cache-control", b"no-store"))
                await send(message)

            try:
                manager_task = asyncio.create_task(
                    manager.handle_request(scope, bounded_receive, no_store_send)
                )

                async def watch_disconnect() -> None:
                    disconnect_task = asyncio.create_task(disconnect_event.wait())
                    done, pending = await asyncio.wait(
                        [manager_task, disconnect_task], return_when=asyncio.FIRST_COMPLETED
                    )
                    if disconnect_task in done:
                        manager_task.cancel()
                    else:
                        disconnect_task.cancel()

                await watch_disconnect()
                await manager_task
            except asyncio.CancelledError:
                if disconnect_event.is_set():
                    pass
                else:
                    manager_task.cancel()
                    try:
                        await manager_task
                    except asyncio.CancelledError:
                        pass
                    raise
            except IngressLimitError as exc:
                if not response_started:
                    await JSONResponse(
                        {"error": "request_ingress_limit"},
                        status_code=exc.status_code,
                        headers={"Cache-Control": "no-store"},
                    )(scope, receive, send)
            finally:
                pump_task.cancel()

    return Starlette(
        routes=[
            *create_protected_resource_routes(
                AnyHttpUrl(settings.oauth.resource),
                [AnyHttpUrl(settings.oauth.issuer)],
                scopes_supported=["workstream:access", "workstream-mcp-audience"],
                resource_name="Workstream",
            ),
            Route("/mcp", Endpoint(), methods=["POST", "GET", "DELETE"]),
        ],
        lifespan=lifespan,
    )
