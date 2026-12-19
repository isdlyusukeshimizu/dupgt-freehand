"""MCP entry point. Local stdio and persistent loopback HTTP share one scorer."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .catalog import Catalog, Rating
from .demo_trace import trace
from .model_adapter import PortableScorer


def make_server(bundle: Path, port: int) -> FastMCP:
    catalog = Catalog(bundle)
    scorer = PortableScorer(bundle / "model.npz")
    catalog.check_dimensions(scorer)
    server = FastMCP("dupgt", host="127.0.0.1", port=port,
                     json_response=True, stateless_http=True)

    @server.tool()
    def get_reading_profile(reader_id: str) -> dict:
        """Get the saved study reader's recent high/low book ratings. Requires a known source reader ID."""
        return catalog.profile(reader_id)

    @server.tool()
    def search_catalog(domain: Literal["books", "movies"], query: str,
                       limit: Annotated[int, Field(ge=1, le=30)] = 10) -> dict:
        """Resolve an actual title or external ID in this bundle's book or movie catalog."""
        found = catalog.find(domain, query, limit)
        if catalog.bundle == "synthetic-demo" and domain == "movies":
            ids = ",".join(item["id"] for item in found["matches"]) or "-"
            exact = any(item["title"] == query.strip() for item in found["matches"])
            trace(f"search_catalog matched={ids} exact_title={'yes' if exact else 'no'}")
        return found

    @server.tool()
    def recommend_movies(reader_id: str, top_k: Annotated[int, Field(ge=1, le=50)] = 3,
                         candidate_movie_ids: list[str] | None = None,
                         exclude_movie_ids: list[str] | None = None,
                         book_updates: list[Rating] | None = None) -> dict:
        """Rank known movies by raw DUPGT-CDR predicted rating. Optionally exclude movies or supply a shortlist.
        Book updates replace earlier ratings of the same book and apply to this call only. Each list is ordered
        oldest to newest. Pass prior conversation updates again if still applicable. Scores are not probabilities."""
        result = catalog.recommend(scorer, reader_id, top_k, candidate_movie_ids,
                                   exclude_movie_ids or [], book_updates or [])
        if catalog.bundle == "synthetic-demo":
            excluded = ",".join(exclude_movie_ids or []) or "-"
            ranked = ",".join(item["movie_id"] for item in result["recommendations"]) or "-"
            trace(f"recommend_movies reader={reader_id} top_k={top_k} exclude={excluded} ranked={ranked}")
        return result

    return server


def main():
    parser = argparse.ArgumentParser(description="Serve a trained Books → Movies DUPGT-CDR bundle.")
    parser.add_argument("--bundle", type=Path, required=True, help="Directory containing catalog.json and model.npz")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--port", type=int, default=8765, help="Local HTTP port (default 8765)")
    args = parser.parse_args()
    make_server(args.bundle, args.port).run(transport=args.transport)


if __name__ == "__main__":
    main()
