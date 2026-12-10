"""Versioned prompt templates: ``templates/<name>/<version>.md.j2``.

The version used for every run is recorded in traces / eval reports so results stay comparable.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

_DIR = Path(__file__).parent / "templates"


@lru_cache
def _env() -> Environment:
    return Environment(loader=FileSystemLoader(_DIR), undefined=StrictUndefined, trim_blocks=True,
                       lstrip_blocks=True, keep_trailing_newline=False)


def render(name: str, version: str, **variables: Any) -> str:
    return _env().get_template(f"{name}/{version}.md.j2").render(**variables).strip()


def versions(name: str) -> list[str]:
    return sorted(p.name.removesuffix(".md.j2") for p in (_DIR / name).glob("*.md.j2"))
