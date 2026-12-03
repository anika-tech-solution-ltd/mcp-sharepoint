"""Tool execution wrapper: standardised results, standardised errors and an audit trail.

Every tool call emits exactly one ``tool_call`` audit record with the caller identity,
arguments (truncated), outcome and duration. Unexpected exceptions are logged in full on
the server but only a generic message is returned to the client.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel

from .graph.errors import GraphError

audit_logger = logging.getLogger("mcp_sharepoint.audit")
logger = logging.getLogger(__name__)

_MAX_ARG_LEN = 300


def current_caller() -> dict[str, Any]:
    token = get_access_token()
    if token is None:
        return {"kind": "anonymous", "name": None, "client_id": None}
    claims = token.claims or {}
    return {
        "kind": claims.get("principal_kind", "unknown"),
        "name": claims.get("principal_name"),
        "client_id": token.client_id,
        "tenant_id": claims.get("tid"),
    }


def _safe_args(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str) and len(value) > _MAX_ARG_LEN:
            value = value[:_MAX_ARG_LEN] + "...(truncated)"
        out[key] = value
    return out


def error_result(payload: dict[str, Any]) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], is_error=True)


async def run_tool(
    name: str, args: dict[str, Any], call: Callable[[], Awaitable[BaseModel]]
) -> CallToolResult:
    started = time.perf_counter()
    outcome = "success"
    try:
        model = await call()
        data = model.model_dump(mode="json")
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
            structured_content=data,
        )
    except GraphError as exc:
        outcome = exc.code
        return error_result(exc.to_payload())
    except Exception:
        outcome = "internalError"
        logger.exception("Unhandled error in tool %s", name)
        return error_result(
            {"error": {"code": "internalError", "message": "Unexpected server error", "status": 500}}
        )
    finally:
        audit_logger.info(
            "tool_call %s %s",
            name,
            outcome,
            extra={
                "event": "tool_call",
                "tool": name,
                "outcome": outcome,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "caller": current_caller(),
                "arguments": _safe_args(args),
            },
        )
