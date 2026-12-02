"""Sayari's graph as MCP tools, for an AgentRun agent.

Reuses sayari-kyb's `SayariClient`, so the same requests hit the same disk cache. Cache-only
by default: a request the cache lacks is an error the agent sees, never a silent empty answer.
With `--live`, misses go to the API and are written to this repo's own cache, never to
sayari-kyb's committed one.

Every tool returns trimmed JSON with Sayari entity IDs, so the agent can cite them. Lists are
capped, and each answer says when it was cut.

Serves streamable HTTP on 127.0.0.1 behind a bearer token. AgentRun needs
`AGENTRUN_MCP_ALLOW_LOOPBACK=1` to reach it.
"""

import argparse
import hmac
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any

import uvicorn
from dotenv import load_dotenv
from kyb.clients.cache import CacheMissError, DiskCache
from kyb.clients.sayari import SayariApiError, SayariClient, Traversal, TraversalPath
from mcp.server.mcpserver import MCPServer

REPO = Path(__file__).resolve().parents[2]
SAYARI_KYB = REPO.parent / "sayati-takehome"
BASE_CACHE = SAYARI_KYB / "data" / "cache" / "sayari"  # read only
OWN_CACHE = REPO / "data" / "cache" / "sayari"  # live answers land here
TOKEN_FILE = Path.home() / ".config" / "sayari-mcp" / "token"

MAX_CANDIDATES = 5
MAX_PATHS = 25
MAX_SUPPLIERS = 30
MAX_NEWS = 20
SNIPPET_CHARS = 300


class LayeredCache(DiskCache):
    """Reads this repo's cache, then sayari-kyb's; writes only to this repo's."""

    def __init__(self, own: Path, base: Path) -> None:
        super().__init__(own)
        self._base = DiskCache(base)

    def get(self, path: str, params: dict[str, Any]) -> Any | None:
        found = super().get(path, params)
        return found if found is not None else self._base.get(path, params)


def make_client(live: bool) -> SayariClient:
    credentials = ("", "")
    if live:
        load_dotenv(REPO / ".env")  # this repo's .env only
        client_id = os.environ.get("SAYARI_CLIENT_ID", "")
        client_secret = os.environ.get("SAYARI_CLIENT_SECRET", "")
        if not (client_id and client_secret):
            sys.exit("--live needs SAYARI_CLIENT_ID and SAYARI_CLIENT_SECRET in this repo's .env")
        credentials = (client_id, client_secret)
    client = SayariClient(cache_dir=OWN_CACHE, live=live, credentials=credentials)
    client._cache = LayeredCache(OWN_CACHE, BASE_CACHE)  # the client builds its own DiskCache
    return client


def _entity(raw: Any) -> dict[str, Any]:
    return {
        "entity_id": raw.id,
        "name": raw.label,
        "type": raw.type,
        "countries": raw.countries,
        "sanctioned": raw.sanctioned,
    }


def _path(item: TraversalPath) -> dict[str, Any]:
    hops = []
    for hop in item.path:
        relationships = [
            {
                "type": kind,
                "former": rel.former,
                "percentage": rel.most_recent_percentage,
                "last_observed": rel.last_observed,
            }
            for kind, rel in hop.relationships.items()
        ]
        hops.append({"entity": _entity(hop.entity), "relationships": relationships})
    return {"hops": hops, "target": _entity(item.target)}


def _traversal(found: Traversal) -> dict[str, Any]:
    return {
        "paths": [_path(item) for item in found.paths[:MAX_PATHS]],
        "paths_returned": min(len(found.paths), MAX_PATHS),
        "paths_found": len(found.paths),
        "cut_by_this_tool": len(found.paths) > MAX_PATHS,
        "more_pages_at_sayari": found.more_pages,
        "sayari_partial_results": found.partial_results,
    }


def build(client: SayariClient) -> MCPServer:
    mcp = MCPServer("sayari")

    def answer(fetch: Any) -> str:
        try:
            return json.dumps(fetch(), ensure_ascii=False, default=str)
        except CacheMissError as error:
            return json.dumps({"error": "not_in_cache", "detail": str(error)})
        except SayariApiError as error:
            return json.dumps({"error": "sayari_api_error", "detail": str(error)})

    @mcp.tool()
    def sayari_resolve(name: str, country: str, address: str | None = None) -> str:
        """Find Sayari entities matching a company. `country` is an ISO 3166-1 alpha-3 code
        (DEU, USA, CHN). Pass the address when you have it: it sharpens the match. Returns up
        to 5 candidates, best first, each with its Sayari entity_id."""

        def fetch() -> dict[str, Any]:
            found = client.resolve(name, address, country)
            return {
                "candidates": [
                    {
                        "entity_id": c.entity_id,
                        "name": c.label,
                        "score": c.score,
                        "match_strength": c.match_strength,
                        "countries": c.countries,
                        "addresses": c.addresses[:2],
                    }
                    for c in found[:MAX_CANDIDATES]
                ],
                "candidates_found": len(found),
            }

        return answer(fetch)

    @mcp.tool()
    def sayari_entity(entity_id: str) -> str:
        """One Sayari entity: name, countries, whether it is sanctioned itself, its
        identifiers (LEI, registry numbers) and the risk flags Sayari raises on it."""

        def fetch() -> dict[str, Any]:
            found = client.entity_summary(entity_id)
            flags = {
                code: {"value": flag.value, "level": flag.level}
                for code, flag in found.risk.items()
                if flag.value not in (False, 0, "", None)
            }
            return {
                **_entity(found),
                "identifiers": [{"type": i.type, "value": i.value} for i in found.identifiers],
                "risk_flags": flags,
            }

        return answer(fetch)

    @mcp.tool()
    def sayari_owners(entity_id: str) -> str:
        """Ownership paths upward from an entity (beneficial owners, parents), up to 25. Each
        hop has the owner's entity_id, whether it is sanctioned, and the stake when known.
        `former: true` marks a past owner."""
        return answer(lambda: _traversal(client.ubo(entity_id)))

    @mcp.tool()
    def sayari_watchlist(entity_id: str) -> str:
        """Paths from an entity to watchlisted or sanctioned entities, in any direction, up to
        25. Judge each hop: a path through a former relationship or a distant affiliate is
        weaker than a direct owner."""
        return answer(lambda: _traversal(client.watchlist(entity_id)))

    @mcp.tool()
    def sayari_supply_chain(entity_id: str) -> str:
        """Upstream suppliers up to 2 tiers, from trade records. Returns only suppliers Sayari
        flags with a risk factor (sanctions, forced labour / UFLPA, export controls, state
        ownership), up to 30, with their tier and the HS codes traded."""

        def fetch() -> dict[str, Any]:
            found = client.upstream(entity_id)
            tiers: dict[str, int] = {}
            codes: dict[str, set[str]] = {}
            for item in found.data.paths:
                for hop in item.path:
                    tiers[hop.entity_id] = min(tiers.get(hop.entity_id, hop.tier), hop.tier)
                    codes.setdefault(hop.entity_id, set()).update(
                        c.hs_code for c in hop.components if c.hs_code
                    )
            risky = [e for e in found.data.entities.values() if e.risk_factors]
            risky.sort(key=lambda e: (tiers.get(e.id, 99), e.label))
            return {
                "flagged_suppliers": [
                    {
                        "entity_id": e.id,
                        "name": e.label,
                        "countries": e.countries,
                        "tier": tiers.get(e.id),
                        "risk_factors": e.risk_factors,
                        "hs_codes": sorted(codes.get(e.id, set()))[:10],
                    }
                    for e in risky[:MAX_SUPPLIERS]
                ],
                "flagged_found": len(risky),
                "suppliers_explored": found.explored_count,
                "sayari_partial_results": found.partial_results,
            }

        return answer(fetch)

    @mcp.tool()
    def sayari_news(name: str) -> str:
        """Sayari's negative-news search for a company name: up to 20 articles, newest first,
        each with its date (null when unknown) and Sayari's risk topics. An article can be
        about another company with the same name: check before you rely on it."""

        def fetch() -> dict[str, Any]:
            found = client.negative_news(name)
            found.sort(key=lambda a: a.published.isoformat() if a.published else "", reverse=True)
            return {
                "articles": [
                    {
                        "title": a.title,
                        "url": a.url,
                        "source": a.source,
                        "published": a.published,
                        "risk_topics": a.risk_flags,
                        "snippet": (a.snippet or "")[:SNIPPET_CHARS],
                    }
                    for a in found[:MAX_NEWS]
                ],
                "articles_found": len(found),
            }

        return answer(fetch)

    return mcp


def load_token() -> str:
    if not TOKEN_FILE.exists():
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(secrets.token_urlsafe(32))
        TOKEN_FILE.chmod(0o600)
    return TOKEN_FILE.read_text().strip()


class BearerAuth:
    """Refuses any request without the token, before it reaches the MCP app."""

    def __init__(self, app: Any, token: str) -> None:
        self._app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self._expected):
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self._app(scope, receive, send)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="call Sayari on a cache miss")
    parser.add_argument("--port", type=int, default=7350)
    args = parser.parse_args()
    mcp = build(make_client(args.live))
    app = BearerAuth(mcp.streamable_http_app(), load_token())
    mode = "live" if args.live else "cache-only"
    print(f"sayari-mcp ({mode}) on http://127.0.0.1:{args.port}/mcp", file=sys.stderr)
    print(f"bearer token in {TOKEN_FILE}", file=sys.stderr)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
