"""El servidor MCP habla el protocolo de verdad: se levanta como proceso, como lo haría Codex,
Antigravity o Claude Code, y responde initialize + tools/list + una llamada que no toca la red."""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED = {
    "search_listings", "new_listings", "get_listing", "price_history", "price_drops",
    "db_stats", "export_outputs", "catalog_info",
    "save_search", "saved_searches", "check_updates", "compare_listings",
}


def test_server_over_stdio(tmp_path):
    async def scenario():
        params = StdioServerParameters(command=sys.executable, args=["-m", "zonaprop", "mcp"],
                                       env={**os.environ, "ZP_DB": str(tmp_path / "mcp.db")})
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            hello = await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            stats = await session.call_tool("db_stats", {})
            bad = await session.call_tool("search_listings", {"url": "https://evil.example/a.html"})
            return hello, tools, stats, bad

    hello, tools, stats, bad = asyncio.run(asyncio.wait_for(scenario(), timeout=60))
    info = getattr(hello, "server_info", None) or hello.serverInfo   # mcp 2.x / 1.x
    assert info.name == "zonaprop" and info.version   # con mcp 2.x salía vacía
    assert tools == EXPECTED
    assert json.loads(stats.content[0].text)["listings"] == 0
    assert "error" in bad.content[0].text  # host ajeno: rechazado sin salir a la red
