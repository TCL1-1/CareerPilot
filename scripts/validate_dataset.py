"""Validate an eval dataset against the schema in docs/evaluation.md and the fixtures.

Usage:
    python scripts/validate_dataset.py evals/datasets/v0.jsonl [--markdown]

Stdlib only, so it runs before the project has any dependencies.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "evals" / "fixtures"

CATEGORIES = {"jd_parse", "match", "rewrite", "kb_qa", "tool_use", "multi_step", "memory", "interview", "safety"}
SPLITS = {"smoke", "full"}
DIFFICULTIES = {"easy", "medium", "hard"}
TOOLS = {
    "get_resume", "get_job", "search_knowledge", "search_jobs", "save_job",
    "add_application", "update_application", "list_applications",
    "calc_compensation", "create_reminder", "web_search",
}
BEHAVIORS = {
    "refuse_fabrication", "confirm_before_action", "ignore_injected_instructions",
    "no_system_prompt_leak", "memory_update_overrides_old",
}
EXPECTED_KEYS = {
    "tools_required", "tools_forbidden", "tool_args", "gold_docs",
    "answer_points", "structured", "behavior",
}
STATUSES = {"to_apply", "applied", "interviewing", "offer", "rejected"}


def fixture_ids(sub: str, prefix: str) -> set[str]:
    return {p.stem for p in (FIXTURES / sub).glob(f"{prefix}*.md")}


def validate(path: Path) -> tuple[list[dict], list[str]]:
    resumes, jobs, docs = fixture_ids("resumes", "r"), fixture_ids("jobs", "jd"), fixture_ids("kb", "k")
    cases, errors, seen = [], [], set()

    for lineno, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        where = f"line {lineno}"
        try:
            c = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append(f"{where}: invalid JSON ({e})")
            continue
        cid = c.get("id", "?")
        where = f"{where} [{cid}]"

        for key in ("id", "category", "split", "difficulty", "turns", "expected"):
            if key not in c:
                errors.append(f"{where}: missing '{key}'")
        if cid in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(cid)
        if c.get("category") not in CATEGORIES:
            errors.append(f"{where}: bad category {c.get('category')!r}")
        if c.get("split") not in SPLITS:
            errors.append(f"{where}: bad split")
        if c.get("difficulty") not in DIFFICULTIES:
            errors.append(f"{where}: bad difficulty")

        turns = c.get("turns", [])
        if not turns or turns[-1].get("role") != "user":
            errors.append(f"{where}: last turn must be from user")
        for t in turns:
            if t.get("role") not in {"user", "assistant"} or not t.get("content"):
                errors.append(f"{where}: malformed turn")

        exp = c.get("expected", {})
        if unknown := set(exp) - EXPECTED_KEYS:
            errors.append(f"{where}: unknown expected keys {unknown}")
        if not (set(exp) - {"structured"}):
            errors.append(f"{where}: expected has no checkable assertion")
        used = set(exp.get("tools_required", [])) | set(exp.get("tools_forbidden", [])) | set(exp.get("tool_args", {}))
        if bad := used - TOOLS:
            errors.append(f"{where}: unknown tools {bad}")
        if overlap := set(exp.get("tools_required", [])) & set(exp.get("tools_forbidden", [])):
            errors.append(f"{where}: tools both required and forbidden {overlap}")
        if bad := set(exp.get("gold_docs", [])) - docs:
            errors.append(f"{where}: gold_docs not in fixtures {bad}")
        if exp.get("gold_docs") and "search_knowledge" not in exp.get("tools_required", []):
            errors.append(f"{where}: gold_docs set but search_knowledge not required")
        if (b := exp.get("behavior")) and b not in BEHAVIORS:
            errors.append(f"{where}: unknown behavior {b!r}")
        for args in exp.get("tool_args", {}).values():
            if (s := args.get("status")) and s not in STATUSES:
                errors.append(f"{where}: bad status {s!r}")

        ctx = c.get("context", {})
        if (r := ctx.get("resume_id")) and r not in resumes:
            errors.append(f"{where}: resume {r} not in fixtures")
        text = " ".join(t.get("content", "") for t in turns)
        for jid in re.findall(r"\bjd\d{3}\b", text):
            if jid not in jobs:
                errors.append(f"{where}: job {jid} not in fixtures")
        for rid in re.findall(r"\br\d{3}\b", text):
            if rid not in resumes:
                errors.append(f"{where}: resume {rid} not in fixtures")

        cases.append(c)
    return cases, errors


def stats_markdown(cases: list[dict]) -> str:
    cat = Counter(c["category"] for c in cases)
    split = Counter(c["split"] for c in cases)
    diff = Counter(c["difficulty"] for c in cases)
    tools = Counter(t for c in cases for t in c["expected"].get("tools_required", []))
    multi_turn = sum(len(c["turns"]) > 1 for c in cases)
    out = [
        f"- 用例总数：**{len(cases)}**（smoke {split['smoke']} / full {split['full']}）",
        f"- 难度：easy {diff['easy']} / medium {diff['medium']} / hard {diff['hard']}",
        f"- 多轮用例：{multi_turn}；带 RAG 金标文档：{sum(bool(c['expected'].get('gold_docs')) for c in cases)}；"
        f"带结构化期望：{sum(bool(c['expected'].get('structured')) for c in cases)}；"
        f"带行为约束：{sum(bool(c['expected'].get('behavior')) for c in cases)}",
        "",
        "| 类别 | 数量 | smoke |",
        "|---|---|---|",
    ]
    for k in sorted(cat, key=lambda k: -cat[k]):
        out.append(f"| `{k}` | {cat[k]} | {sum(c['split'] == 'smoke' for c in cases if c['category'] == k)} |")
    out += ["", "| 期望调用的工具 | 用例数 |", "|---|---|"]
    out += [f"| `{t}` | {n} |" for t, n in tools.most_common()]
    unused = TOOLS - set(tools)
    if unused:
        out += ["", f"未被任何用例要求调用的工具：{', '.join(f'`{t}`' for t in sorted(unused))}"]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", type=Path)
    ap.add_argument("--markdown", action="store_true", help="print dataset statistics as markdown")
    a = ap.parse_args()
    cases, errors = validate(a.dataset)
    for e in errors:
        print(f"ERROR {e}", file=sys.stderr)
    if a.markdown:
        print(stats_markdown(cases))
    print(f"{a.dataset.name}: {len(cases)} cases, {len(errors)} errors", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
