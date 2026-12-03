"""MCP client connections: stdio server processes, or in memory for tests."""

import asyncio
import sys
from importlib import import_module
from pathlib import Path

from mcp import Client, StdioServerParameters

from sentinel.gateway import ToolError
from sentinel.settings import ROOT

SERVERS = ("servicenow", "observability", "probes", "contact_center")


class _Connection:
    """Holds one client open inside a dedicated task, as the client context requires."""

    def __init__(self, target):
        self._ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._run(target))

    async def _run(self, target) -> None:
        try:
            async with Client(target) as client:
                self._ready.set_result(client)
                await self._stop.wait()
        except BaseException as error:
            if not self._ready.done():
                self._ready.set_exception(ToolError(f"MCP server unavailable: {error}"))
            elif not self._stop.is_set():
                raise

    @property
    def alive(self) -> bool:
        return not self._task.done()

    async def client(self):
        return await asyncio.shield(self._ready)

    def discard(self) -> None:
        self._stop.set()

    async def close(self) -> None:
        self.discard()
        await asyncio.gather(self._task, return_exceptions=True)


class McpTransport:
    def __init__(self, targets: dict):
        self.targets = targets
        self._connections: dict[str, _Connection] = {}
        self._retired: list[_Connection] = []

    async def call(self, server: str, tool: str, args: dict) -> dict:
        connection = self._connections.get(server)
        if connection is None or not connection.alive:
            connection = self._connections[server] = _Connection(self.targets[server])
        try:
            client = await connection.client()
            result = await client.call_tool(tool, args)
        except BaseException as error:  # dead or hung server: start a new one next time
            if self._connections.get(server) is connection:
                del self._connections[server]
            connection.discard()
            self._retired.append(connection)
            if isinstance(error, Exception):
                raise ToolError(f"MCP call failed: {error}") from error
            raise
        if result.is_error:
            raise ToolError(" ".join(getattr(block, "text", "") for block in result.content))
        return result.structured_content

    async def close(self) -> None:
        for connection in [*self._connections.values(), *self._retired]:
            await connection.close()
        self._connections.clear()
        self._retired.clear()


def McpStdioTransport(data_dir: Path) -> McpTransport:
    # Servers get only their data directory: no AWS credentials reach tool processes.
    env = {"SENTINEL_DATA_DIR": str(Path(data_dir).resolve()), "PYTHONPATH": str(ROOT)}
    return McpTransport({
        name: StdioServerParameters(
            command=sys.executable, args=["-m", f"sentinel.mcp_servers.{name}_server"],
            env=env, cwd=ROOT)
        for name in SERVERS
    })


def McpMemoryTransport(data_dir: Path) -> McpTransport:
    return McpTransport({
        name: import_module(f"sentinel.mcp_servers.{name}_server").build_server(Path(data_dir))
        for name in SERVERS
    })
