"""Local stdio MCP server. No access to sessions, memory or ticket submission."""

from mcp.server.fastmcp import FastMCP
from typing import Annotated
from pydantic import Field

from toolbox import KB, guide

server = FastMCP("ITSupport Agent manuals")


@server.tool()
def search_guides(
    query: Annotated[str, Field(min_length=1, max_length=400)],
) -> list[dict]:
    """Retrieve up to three support manual entries by problem description."""
    from adaptive import rank, rewrite

    return rank(KB, rewrite(query))[:3] if query.strip() else []


@server.tool()
def read_guide(doc_id: Annotated[str, Field(pattern=r"^[A-Z]{2,4}-[0-9]{2}$")]) -> dict:
    """Return the canonical manual, or an explicit not-found result."""
    return guide(doc_id) or {"error": "No matching guide"}


if __name__ == "__main__":
    server.run(transport="stdio")
