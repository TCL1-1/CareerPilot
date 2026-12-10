"""Stage-1 storage: in-memory repositories behind small interfaces (ADR-0007).

They are replaced by PostgreSQL implementations in stage 2 without changing the tools.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

Status = Literal["to_apply", "applied", "interviewing", "offer", "rejected"]


@dataclass
class Document:
    id: str
    kind: Literal["resume", "job", "kb"]
    title: str
    content: str
    meta: dict[str, str] = field(default_factory=dict)


_FRONT = re.compile(r"^---\n(.*?)\n---\n", re.S)


def _parse(path: Path, kind: Literal["resume", "job", "kb"]) -> Document:
    text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    if m := _FRONT.match(text):
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        text = text[m.end():]
    title = meta.get("title") or next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("#")),
                                      path.stem)
    return Document(path.stem, kind, title, text.strip(), meta)


class DocumentStore:
    def __init__(self, data_dir: Path):
        self.resumes = {p.stem: _parse(p, "resume") for p in sorted((data_dir / "resumes").glob("*.md"))}
        self.jobs = {p.stem: _parse(p, "job") for p in sorted((data_dir / "jobs").glob("*.md"))}
        self.kb = {p.stem: _parse(p, "kb") for p in sorted((data_dir / "kb").glob("*.md"))}


@dataclass
class Application:
    company: str
    position: str
    status: Status = "to_apply"
    job_id: str | None = None
    note: str | None = None
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ApplicationStore:
    def __init__(self, items: list[Application] | None = None):
        self.items: list[Application] = list(items or [])

    def add(self, app: Application) -> Application:
        self.items.append(app)
        return app

    def find(self, company: str) -> list[Application]:
        key = company.strip().lower()
        return [a for a in self.items if key in a.company.lower() or a.company.lower() in key]

    def list(self, status: Status | None = None) -> list[Application]:
        return [a for a in self.items if status is None or a.status == status]


@dataclass
class Reminder:
    title: str
    due: str


class ReminderStore:
    def __init__(self) -> None:
        self.items: list[Reminder] = []

    def add(self, r: Reminder) -> Reminder:
        self.items.append(r)
        return r
