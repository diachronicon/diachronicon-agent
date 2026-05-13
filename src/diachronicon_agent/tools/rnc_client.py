from __future__ import annotations

from typing import Any

import httpx
from pydantic_ai.mcp import MCPServerStreamableHTTP


def build_mcp_server(
    *,
    url: str,
    token: str,
    http_timeout: float = 120.0,
    init_timeout: float = 30.0,
    read_timeout: float = 600.0,
) -> MCPServerStreamableHTTP:
    """Construct an authenticated MCP client for the remote RNC server.

    The bearer token is the RNC API token from
    https://ruscorpora.ru/accounts/profile/for-devs. The corpus is a slow
    backend: the defaults below leave generous room for an initial handshake
    and for paginated concordance pulls that can take a minute or more."""
    http_client = httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(http_timeout),
    )
    return MCPServerStreamableHTTP(
        url,
        http_client=http_client,
        timeout=init_timeout,
        read_timeout=read_timeout,
    )


async def call_concordance(
    server: MCPServerStreamableHTTP, args: dict[str, Any]
) -> dict[str, Any]:
    """Invoke the server's ``concordance`` tool and return its raw JSON payload."""
    result = await server.direct_call_tool("concordance", args)
    return result if isinstance(result, dict) else {"raw": result}


async def read_corpus_info(server: MCPServerStreamableHTTP, code: str) -> str:
    """Read ``rnc://{code}/info`` resource. Returns an empty string on failure."""
    try:
        content = await server.read_resource(f"rnc://{code}/info")
    except Exception:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c) for c in content)
    return str(content)
