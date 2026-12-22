"""A small real MCP server for the tests: a notebook."""

import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("notebook")
notes = ["Dana: dana@harbour.example"]


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def find_note(word: str) -> str:
    """Find notes that contain a word."""
    return "\n".join(n for n in notes if word.lower() in n.lower()) or "nothing found"


@server.tool(annotations=ToolAnnotations(destructiveHint=False))
def add_note(text: str, urgent: bool = False) -> str:
    """Add a note."""
    notes.append(text)
    return f"{len(notes)} notes"


@server.tool()
def delete_all() -> str:
    """Delete every note."""
    notes.clear()
    return "gone"


@server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def broken() -> str:
    """Always fails."""
    raise ValueError("no ink")


if __name__ == "__main__":
    if "--fail" in sys.argv:
        sys.exit(3)
    server.run()
