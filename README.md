# Meraki MCP

Standalone Cisco Meraki MCP server for Codex, Claude, and other MCP clients.

## Local-Only Use

This repository is meant for local development and trusted demo environments.

- Default bind address is `127.0.0.1`.
- There is no authentication or rate limiting layer.
- Do not expose it directly to the public internet.

## Scope

This project serves a compact, structured MCP tool surface over HTTP at `/mcp`.

Included tools:

- `list_organizations`
- `list_networks`
- `summarize_network_health`
- `summarize_device_health`
- `summarize_wifi_connection_quality`
- `summarize_wifi_failed_connections`
- `rank_aps_by_wifi_issues`
- `inspect_wifi_client_experience`
- `audit_wireless_baseline`
- `diagnose_slow_internet`

## Environment

Start from [`./.env.example`](./.env.example) or export the same variables in your shell.

Key variables:

- `MERAKI_MODE=local|demo`
- `MERAKI_API_KEY` for local mode
- `DEMO_MERAKI_API_KEY` for demo mode
- `MERAKI_ORGANIZATION_ID=<org-id>`
- `MERAKI_SANITIZE_LOCAL=true|false`
- `MERAKI_ALIAS_ENTITY_NAMES=true|false`
- `MERAKI_CACHE_TTL_SECONDS=300`
- `MERAKI_TOP_N=5`
- `MERAKI_TOOL_ENTITY_LIMIT=10`
- `MERAKI_HTTP_HOST=127.0.0.1`
- `MERAKI_HTTP_PORT=8000`
- `MCP_TRANSPORT=streamable-http`
- `MERAKI_LOG_LEVEL=INFO`

## Run Locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python -m meraki_mcp
```

The server listens on `http://127.0.0.1:8000/mcp` by default.

## Docker

A simple container image is available via [`Dockerfile`](./Dockerfile).

When this service is run through the compose stack in [`../meraki-demo/docker-compose.yml`](../meraki-demo/docker-compose.yml), Docker overrides:

- `MERAKI_HTTP_HOST=0.0.0.0`
- `MERAKI_HTTP_PORT=8000`

That lets the demo backend reach the MCP server at `http://meraki-mcp:8000/mcp` over the internal Docker network without exposing the MCP service publicly.
When the MCP server binds to a non-local host like `0.0.0.0`, the local-only DNS rebinding protection is disabled so Docker-internal `Host: meraki-mcp:8000` requests are accepted.

## Checks

```bash
ruff check .
pytest -q
```

## Extending Tools

Adding a new MCP tool is meant to be lightweight:

1. Add the Meraki data shaping logic under [`src/meraki_mcp/tools`](./src/meraki_mcp/tools).
2. Register the tool with `@mcp.tool()` in the relevant module or in [`src/meraki_mcp/server.py`](./src/meraki_mcp/server.py).
3. Add a focused pytest case under [`tests`](./tests).

The easiest way to stay consistent is to copy an existing tool from [`discovery.py`](./src/meraki_mcp/tools/discovery.py), [`wifi.py`](./src/meraki_mcp/tools/wifi.py), or [`internet.py`](./src/meraki_mcp/tools/internet.py).

## Notes

- The server uses read-only Meraki dashboard calls.
- Tool outputs are intentionally compressed and schema-driven.
- Demo mode sanitizes IPs, MACs, and serials by default.
