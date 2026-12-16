"""Local stdio MCP server. No access to sessions, memory or ticket submission."""

from mcp.server.fastmcp import FastMCP

from toolbox import KB, guide

server = FastMCP("ITSupport Agent manuals")


@server.tool()
def search_guides(query: str) -> list[dict]:
    """Retrieve up to three support manual entries by problem description."""
    return KB.lookup(query[:400], k=3) if query.strip() else []


@server.tool()
def read_guide(doc_id: str) -> dict:
    """Return the canonical manual, or an explicit not-found result."""
    return guide(doc_id) or {"error": "No matching guide"}


if __name__ == "__main__":
    server.run(transport="stdio")
