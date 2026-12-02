# sayari-kyb-agentrun

[sayari-kyb](../sayati-takehome)'s supplier due diligence, rebuilt on
[AgentRun](https://github.com/Parcha-ai/agentrun) to learn how it works.

- `src/sayari_mcp/`: Sayari's graph as MCP tools (resolve, entity, owners, watchlist, supply
  chain, news), on sayari-kyb's client and cache.
- `templates/kyb-sayari/`: AgentRun's `kyb` template (Apache-2.0, Parcha Labs), as bundled
  with AgentRun 0.4.14, with a Sayari MCP need added.
- `docs/comparison.md`: sayari-kyb vs the template, the integration plan, and what building it
  turned up.

## Sayari MCP server

```sh
uv sync
uv run pytest -q          # offline, against sayari-kyb's committed cache
uv run sayari-mcp         # cache-only, http://127.0.0.1:7350/mcp
uv run sayari-mcp --live  # cache misses go to Sayari; needs SAYARI_CLIENT_ID and
                          # SAYARI_CLIENT_SECRET in this repo's .env
```

The bearer token is in `~/.config/sayari-mcp/token` (made on first start, mode 600). Add the
server in AgentRun under Settings → MCP servers, toolkit `sayari`, with that token. AgentRun
must run with `AGENTRUN_MCP_ALLOW_LOOPBACK=1`.
