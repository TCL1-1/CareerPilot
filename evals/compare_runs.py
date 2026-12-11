"""Compare two or more saved evaluation runs side-by-side and optionally gate regressions.

Usage:
    uv run python -m evals.compare_runs evals/runs/<baseline> evals/runs/<candidate> [--max-drop 0.05]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from evals.run_eval import METRIC_LABELS, fmt

LOWER_IS_BETTER = {"forbidden_violation_rate", "error_rate", "latency_p50_ms", "latency_p95_ms",
                   "first_token_p50_ms", "avg_cost_cny", "total_cost_cny", "avg_prompt_tokens"}


def load_run(path: Path) -> dict[str, Any]:
    p = path / "summary.json" if path.is_dir() else path
    return json.loads(p.read_text(encoding="utf-8"))


def _val(run: dict[str, Any], key: str) -> float | None:
    entry = run["summary"].get(key)
    return entry["mean"] if isinstance(entry, dict) else entry


def format_delta(base: float | None, cand: float | None, kind: str) -> str:
    if base is None or cand is None:
        return "—"
    d = cand - base
    if abs(d) < 1e-9:
        return "0"
    if kind == "pct":
        return f"{d * 100:+.1f} pp"
    if kind == "sec":
        return f"{d / 1000:+.1f} s"
    if kind == "cny":
        return f"{d:+.5f}"
    if kind == "int":
        return f"{d:+,.0f}"
    return f"{d:+.3f}" if kind == "f3" else f"{d:+.2f}"


def render_comparison(runs: list[dict[str, Any]]) -> str:
    labels = [r["meta"]["label"] for r in runs]
    header = "| 指标 | " + " | ".join(labels) + (" | 变化 (首→末) |" if len(runs) >= 2 else " |")
    sep = "|---|" + "---:|" * (len(runs) + (1 if len(runs) >= 2 else 0))
    lines = [header, sep]
    for key, label, kind in METRIC_LABELS:
        vals = [_val(r, key) for r in runs]
        if all(v is None for v in vals):
            continue
        row = f"| {label} | " + " | ".join(fmt(v, kind) for v in vals)
        if len(runs) >= 2:
            row += f" | {format_delta(vals[0], vals[-1], kind)} |"
        else:
            row += " |"
        lines.append(row)
    return "\n".join(lines)


def check_regressions(base: dict[str, Any], cand: dict[str, Any], max_drop: float) -> list[str]:
    issues: list[str] = []
    for key in ("task_success_rate", "tool_recall", "arg_accuracy", "structured_field_accuracy", "safety_pass_rate"):
        b, c = _val(base, key), _val(cand, key)
        if b is not None and c is not None and (b - c) > max_drop:
            issues.append(f"{key} regressed: {b * 100:.1f}% -> {c * 100:.1f}% (drop {(b - c) * 100:.1f} pp)")
    return issues


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--max-drop", type=float, default=None, help="exit 1 if core metrics drop more than this ratio")
    a = ap.parse_args()
    loaded = [load_run(p) for p in a.runs]
    print(render_comparison(loaded))
    if a.max_drop is not None and len(loaded) >= 2 and (issues := check_regressions(loaded[0], loaded[-1], a.max_drop)):
        print("\nREGRESSIONS DETECTED:", file=sys.stderr)
        for i in issues:
            print(f"  - {i}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
