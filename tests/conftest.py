"""Test fixtures with isolated state and optional real AstrBot imports."""

import importlib
import importlib.util
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from connector.store import MemoryStore  # noqa: E402


@pytest_asyncio.fixture
async def store(tmp_path):
    memory = MemoryStore(tmp_path / "state" / "memory.sqlite3")
    await memory.open()
    yield memory
    await memory.close()


@pytest.fixture(scope="session")
def adapter(tmp_path_factory):
    source = os.environ.get("ASTRBOT_SOURCE")
    if source:
        sys.path.insert(0, source)
    if importlib.util.find_spec("astrbot") is None:
        pytest.skip("Set ASTRBOT_SOURCE to run compatibility tests against AstrBot")
    os.environ["ASTRBOT_ROOT"] = str(tmp_path_factory.mktemp("astrbot"))
    name = "astrbot_plugin_hindsight_connector"
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    return importlib.import_module(name + ".main")
