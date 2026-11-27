"""Make the repository root importable so tests can use ``backend.app...``."""

from __future__ import annotations

import asyncio
import inspect
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.data import DatasetConfig, build_dataset  # noqa: E402
from backend.app.tools import build_registry  # noqa: E402


def pytest_pyfunc_call(pyfuncitem):
    """Run coroutine tests without requiring an external pytest plugin."""

    testfunction = pyfuncitem.obj
    if not inspect.iscoroutinefunction(testfunction):
        return None
    kwargs = {
        name: pyfuncitem.funcargs[name]
        for name in pyfuncitem._fixtureinfo.argnames
        if name in pyfuncitem.funcargs
    }
    asyncio.run(testfunction(**kwargs))
    return True


@pytest.fixture(scope="session")
def dataset():
    """Default small dataset, built once for the whole test session."""

    return build_dataset(DatasetConfig(seed=20261124))


@pytest.fixture()
def registry(dataset):
    return build_registry(dataset)

