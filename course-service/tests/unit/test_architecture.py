import ast
import asyncio
from pathlib import Path

import pytest

from course_service.infrastructure.persistence.locks import ReadWriteLock

PACKAGE_ROOT = Path(__file__).parents[2] / "src" / "course_service"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    return imported


def test_domain_has_no_dependencies_on_other_application_layers():
    forbidden = (
        "course_service.application",
        "course_service.infrastructure",
        "course_service.web",
    )
    for path in (PACKAGE_ROOT / "domain").rglob("*.py"):
        assert not any(name.startswith(forbidden) for name in _imports(path)), path


def test_application_services_and_ports_do_not_import_web_or_infrastructure():
    forbidden = ("course_service.web", "course_service.infrastructure")
    paths = [
        *(PACKAGE_ROOT / "application" / "services").rglob("*.py"),
        PACKAGE_ROOT / "application" / "ports.py",
        *(PACKAGE_ROOT / "application" / "models").rglob("*.py"),
        PACKAGE_ROOT / "application" / "message_contracts.py",
    ]
    for path in paths:
        assert not any(name.startswith(forbidden) for name in _imports(path)), path


@pytest.mark.asyncio
async def test_keyed_lock_registry_releases_unused_locks():
    from course_service.infrastructure.persistence.locks import (
        KeyedLockRegistry,
    )

    registry = KeyedLockRegistry()
    async with registry.lock_for("create", "key"):
        assert len(registry._locks) == 1
    assert registry._locks == {}


@pytest.mark.asyncio
async def test_cancelled_writer_does_not_leave_read_write_lock_blocked():
    lock = ReadWriteLock()
    async with lock.read_lock():
        writer = asyncio.create_task(_wait_for_write_lock(lock))
        async with asyncio.timeout(1):
            while not lock._writer:
                await asyncio.sleep(0)
        writer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await writer

    async with asyncio.timeout(1):
        async with lock.read_lock():
            pass


async def _wait_for_write_lock(lock: ReadWriteLock) -> None:
    async with lock.write_lock():
        pass
