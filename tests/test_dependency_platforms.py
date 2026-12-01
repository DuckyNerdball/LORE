from __future__ import annotations

import tomllib
from pathlib import Path

from packaging.requirements import Requirement


def _lancedb_requirements() -> list[Requirement]:
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    with pyproject.open("rb") as handle:
        dependencies = tomllib.load(handle)["project"]["dependencies"]
    return [Requirement(raw) for raw in dependencies if "lancedb" in raw]


def _selected(requirements: list[Requirement], environment: dict[str, str]) -> set[str]:
    return {
        requirement.name
        for requirement in requirements
        if requirement.marker is None or requirement.marker.evaluate(environment)
    }


def test_linux_x86_64_uses_the_non_avx_lancedb_wheel() -> None:
    requirements = _lancedb_requirements()

    assert _selected(
        requirements,
        {"platform_system": "Linux", "platform_machine": "x86_64"},
    ) == {"lancedb-compat"}
    assert _selected(
        requirements,
        {"platform_system": "Linux", "platform_machine": "aarch64"},
    ) == {"lancedb"}
    assert _selected(
        requirements,
        {"platform_system": "Windows", "platform_machine": "AMD64"},
    ) == {"lancedb"}
