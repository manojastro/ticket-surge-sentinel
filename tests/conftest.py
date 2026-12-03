from types import SimpleNamespace

import pytest

from sentinel.policy import load_policy, load_services
from sentinel.settings import ROOT


@pytest.fixture(scope="session")
def policy():
    return load_policy(ROOT / "config/policy.yaml")


@pytest.fixture(scope="session")
def services():
    return load_services(ROOT / "config/services.yaml")


class FailingTransport:
    """Real in-memory MCP, with chosen tools (by prefix) raising."""

    def __init__(self, inner, fail: tuple[str, ...]):
        self.inner, self.fail = inner, fail

    async def call(self, server, tool, args):
        if f"{server}.{tool}".startswith(self.fail):
            raise RuntimeError(f"{server} unavailable")
        return await self.inner.call(server, tool, args)

    async def close(self):
        await self.inner.close()


@pytest.fixture
async def make_env(tmp_path, base_data):
    from sentinel.cases import CaseService
    from sentinel.scenarios import load_scenario, materialise
    from sentinel.settings import load_settings
    from sentinel.transport import McpMemoryTransport

    open_services = []

    async def build(name, fail=(), reset=True):
        data_dir = tmp_path / "runtime"
        settings = load_settings({
            "DATA_DIR": str(data_dir), "DB_PATH": str(tmp_path / "sentinel.db"),
            "AUDIT_PATH": str(tmp_path / "audit.jsonl"), "OUTBOX_DIR": str(tmp_path / "outbox"),
        })
        if reset:
            materialise(load_scenario(name), base_data, data_dir)
        transport = McpMemoryTransport(data_dir)
        if fail:
            transport = FailingTransport(transport, tuple(fail))
        service = await CaseService.create(settings, transport)
        open_services.append(service)

        async def restart():
            await service.close()
            open_services.remove(service)
            return await build(name, fail, reset=False)

        return SimpleNamespace(service=service, settings=settings, data_dir=data_dir, restart=restart)

    yield build
    for service in open_services:
        await service.close()


@pytest.fixture(scope="session")
def base_data(tmp_path_factory):
    from sentinel.datagen import generate

    out = tmp_path_factory.mktemp("base")
    generate(out, seed=42)
    return out
