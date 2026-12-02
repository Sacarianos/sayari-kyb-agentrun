"""The MCP tools against sayari-kyb's committed cache: offline, no keys."""

import asyncio
import json

import httpx
import pytest
from sayari_mcp.server import BearerAuth, build, make_client

BOSCH = "vo4mAQFjLR-65BNY5iuM2g"  # list_3 row 1, matched by sayari-kyb


@pytest.fixture(scope="module")
def mcp():
    return build(make_client(live=False))


def call(mcp, tool, **args):
    result = asyncio.run(mcp.call_tool(tool, args))
    return json.loads(result.content[0].text)


def test_resolve_from_cache(mcp):
    # sayari-kyb resolves with the legal name (legal_name.py), so that is what is cached.
    # "Bosch" alone resolves to four other entities.
    found = call(
        mcp,
        "sayari_resolve",
        name="Robert Bosch GmbH",
        country="DEU",
        address="Robert-Bosch-Platz 1 70839 Gerlingen",
    )
    assert BOSCH in [c["entity_id"] for c in found["candidates"]]


def test_cache_miss_is_an_error_not_empty(mcp):
    found = call(mcp, "sayari_resolve", name="Bosch", country="DEU", address="nowhere")
    assert found["error"] == "not_in_cache"


def test_entity_owners_watchlist_supply_chain_news(mcp):
    entity = call(mcp, "sayari_entity", entity_id=BOSCH)
    assert entity["entity_id"] == BOSCH and "risk_flags" in entity
    for tool in ("sayari_owners", "sayari_watchlist"):
        paths = call(mcp, tool, entity_id=BOSCH)
        assert paths["paths_returned"] <= 25
    chain = call(mcp, "sayari_supply_chain", entity_id=BOSCH)
    assert chain["flagged_found"] >= len(chain["flagged_suppliers"])
    news = call(mcp, "sayari_news", name="Bosch")
    assert news["articles_found"] >= len(news["articles"])


def test_request_without_token_is_refused(mcp):
    app = BearerAuth(mcp.streamable_http_app(), "secret")

    async def post(headers):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
            return await http.post("/mcp", headers=headers, json={})

    assert asyncio.run(post({})).status_code == 401
    assert asyncio.run(post({"Authorization": "Bearer wrong"})).status_code == 401
