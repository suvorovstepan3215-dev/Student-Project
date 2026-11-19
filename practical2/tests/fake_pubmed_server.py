"""In-process stand-in for the Glama PubMed MCP endpoint used by protocol tests."""

from __future__ import annotations

import argparse

from mcp.server.mcpserver import MCPServer

server = MCPServer(name="pubmed-fixture", version="0.0.1", log_level="WARNING")


@server.tool(title="PubMed search", description="Test fixture; no outbound HTTP.")
def pubmed_search_articles(query: str, max_results: int = 5) -> dict:
    return {
        "query": query,
        "max_results": max_results,
        "articles": [{"pmid": "123", "title": "Synthetic fixture result"}],
    }


@server.tool(title="MeSH lookup", description="Test fixture; no outbound HTTP.")
def pubmed_lookup_mesh(term: str) -> dict:
    return {"term": term, "mesh_id": "D000000"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    server.run(
        transport="streamable-http",
        host="127.0.0.1",
        port=args.port,
        streamable_http_path="/mcp",
        stateless_http=True,
    )


if __name__ == "__main__":
    main()
