"""Local PubMed MCP fixture used by integration tests; it makes no outbound requests."""

from __future__ import annotations

import argparse

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

server = MCPServer(name="pubmed-fixture", version="0.0.1", log_level="WARNING")


@server.tool(
    title="Database info",
    description="Read-only fixture for testing dynamically discovered PubMed tools.",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True, destructive_hint=False),
)
def pubmed_database_info() -> dict:
    return {"database": "PubMed", "recordCount": 1}


@server.tool(title="PubMed search", description="Test fixture; no outbound HTTP.")
def pubmed_search_articles(
    query: str,
    maxResults: int = 5,
    offset: int = 0,
    summaryCount: int = 1,
) -> dict:
    pmids = [str(37806223 + index) for index in range(maxResults)]
    summaries = [
        {
            "pmid": pmid,
            "title": "Synthetic fixture: NEWS2 validation" if index == 0 else f"Synthetic article {index + 1}",
            "authors": "Example A, Example B",
            "source": "Journal of Test Results",
            "pubDate": "2025-01",
            "doi": f"10.1000/example.{index + 1}",
            "pubmedUrl": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        }
        for index, pmid in enumerate(pmids[:summaryCount])
    ]
    return {
        "query": query,
        "effectiveQuery": query,
        "offset": offset,
        "pmids": pmids,
        "summaries": summaries,
        "searchUrl": "https://pubmed.ncbi.nlm.nih.gov/?term=NEWS2",
        "totalCount": 124,
        "appliedFilters": {},
    }


@server.tool(title="Article metadata", description="Test fixture; no outbound HTTP.")
def pubmed_fetch_articles(
    pmids: list[str],
    includeMesh: bool = True,
    includeGrants: bool = False,
    includeInvestigators: bool = False,
) -> dict:
    return {
        "articles": [
            {
                "pmid": pmid,
                "title": "Synthetic article record",
                "authors": [{"lastName": "Example", "initials": "A"}],
                "journalInfo": {"title": "Journal of Test Results"},
                "pubDate": "2025-01",
                "abstractText": (
                    "The synthetic study evaluates an early warning score in a fictional cohort. "
                    "This fixture demonstrates how an abstract can be shortened for an article card. "
                    "It contains no real patient data or clinical findings."
                ),
                "meshTerms": ["Early Warning Score"],
                "pmcId": "PMC12947470",
                "doi": "10.1000/example.123",
                "pubmedUrl": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "pmcUrl": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12947470/",
            }
            for pmid in pmids
        ],
        "includeMesh": includeMesh,
        "includeGrants": includeGrants,
        "includeInvestigators": includeInvestigators,
    }


@server.tool(title="Full text", description="Test fixture; no outbound HTTP.")
def pubmed_fetch_fulltext(pmids: list[str]) -> dict:
    return {
        "pmid": pmids[0] if pmids else "",
        "fullText": "Synthetic full text for UI testing.",
    }


@server.tool(title="Europe PMC search", description="Test fixture; no outbound HTTP.")
def pubmed_europepmc_search(query: str, pageSize: int = 5, cursorMark: str = "*") -> dict:
    return {
        "query": query,
        "totalCount": 1,
        "hits": [
            {
                "source": "MED",
                "epmcId": "123",
                "title": "Synthetic Europe PMC record",
                "authors": "Example A",
                "journal": "Journal of Test Results",
                "pubYear": "2025",
                "pmid": "123",
                "epmcUrl": "https://europepmc.org/article/MED/123",
            }
        ],
        "nextCursorMark": cursorMark,
        "pageSize": pageSize,
    }


@server.tool(title="Europe PMC fetch", description="Test fixture; no outbound HTTP.")
def pubmed_europepmc_fetch(records: list[dict]) -> dict:
    return {"records": records}


@server.tool(title="MeSH lookup", description="Test fixture; no outbound HTTP.")
def pubmed_lookup_mesh(term: str) -> dict:
    return {
        "term": term,
        "meshId": "D000000",
        "records": [{"term": term, "meshId": "D000000", "recordType": "descriptor"}],
    }


@server.tool(title="Spell check", description="Test fixture; no outbound HTTP.")
def pubmed_spell_check(query: str) -> dict:
    return {"query": query, "corrected": query, "hasSuggestion": False}


@server.tool(title="Citation lookup", description="Test fixture; no outbound HTTP.")
def pubmed_lookup_citation(citations: list[dict]) -> dict:
    return {
        "results": [
            {"key": citation.get("key", "1"), "pmid": "123", "matched": True, "status": "matched"}
            for citation in citations
        ],
        "totalMatched": len(citations),
        "totalSubmitted": len(citations),
        "totalWarnings": 0,
    }


@server.tool(title="Convert IDs", description="Test fixture; no outbound HTTP.")
def pubmed_convert_ids(ids: list[str], idType: str) -> dict:
    return {
        "records": [{"requestedId": identifier, "pmid": "123"} for identifier in ids],
        "totalConverted": len(ids),
        "totalSubmitted": len(ids),
        "idType": idType,
    }


@server.tool(title="Citation metrics", description="Test fixture; no outbound HTTP.")
def pubmed_fetch_citation_metrics(pmids: list[str], includeClinicalCitations: bool = False) -> dict:
    return {
        "records": [
            {"pmid": pmid, "citationCount": 4, "relativeCitationRatio": 1.2}
            for pmid in pmids
        ],
        "includeClinicalCitations": includeClinicalCitations,
    }


@server.tool(title="Format citations", description="Test fixture; no outbound HTTP.")
def pubmed_format_citations(pmids: list[str], format: str | list[str] = "apa") -> dict:
    formats = format if isinstance(format, list) else [format]
    return {
        "citations": [
            {
                "pmid": pmid,
                "title": "Synthetic formatted citation",
                "citations": {style: f"Example citation in {style.upper()} format." for style in formats},
            }
            for pmid in pmids
        ],
        "totalSubmitted": len(pmids),
        "totalFormatted": len(pmids),
    }


@server.tool(title="Find related", description="Test fixture; no outbound HTTP.")
def pubmed_find_related(
    pmid: str,
    relationship: str = "similar",
    maxResults: int = 10,
    offset: int = 0,
) -> dict:
    return {
        "sourcePmid": pmid,
        "relationship": relationship,
        "offset": offset,
        "articles": [
            {
                "pmid": "456",
                "title": "Synthetic related article",
                "authors": "Example C",
                "source": "Journal of Test Results",
                "pubDate": "2024",
                "pubmedUrl": "https://pubmed.ncbi.nlm.nih.gov/456/",
            }
        ][:maxResults],
        "totalCount": 1,
    }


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
