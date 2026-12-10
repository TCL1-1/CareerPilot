"""Stage-3 Context Compression & Long-Term Memory evaluation runner.

Part A: Long-Conversation Context Compression (3 multi-turn sessions x 9 turns = 27 turns with real tools)
  Compares:
    1. raw        (Baseline: no tool folding, no summary)
    2. fold_tools (Opt 1: fold completed-turn tool outputs)
    3. full_ctx   (Opt 2: fold completed-turn tool outputs + sliding window + incremental LLM summary)
  Measures: Total Prompt Tokens (API billed), Peak Turn Prompt Tokens, Token Reduction %,
            End-of-Session Fact Recall (LLM-as-Judge), and P50 latency.

Part B: Cross-Session Long-Term Memory (evals/datasets/memory_v1.jsonl, 10 scenarios)
  Compares:
    1. no_memory  (Baseline: Session 2 has no recalled long-term memories)
    2. ltm        (Stage 3: Session 1 extract_and_consolidate -> fresh Session 2 recall)
  Measures: Cross-session Recall Pass Rate, Conflict Resolution Accuracy, Noise Rejection Rate.

Usage:
    uv run python -m evals.run_memory_eval --label stage3-eval
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime
from typing import Any

from app.agent import Agent, AgentConfig, RunStats
from app.context import ContextBudget, ContextManager, ContextState
from app.core.config import ROOT, get_settings
from app.llm import LLMGateway, parse_json_object
from app.memory import InMemoryMemoryBackend, MemoryManager
from app.rag import JobRetriever, KnowledgeRetriever, SiliconFlowClient
from app.store import DocumentStore
from app.store.pg import PGStore
from app.tools import ToolContext, default_registry
from evals import metrics as M

# 3 realistic long sessions with heavy tool usage (each 8-9 turns; last 2 turns test long-range fact recall!)
LONG_SESSIONS = [
    {
        "id": "long-01",
        "resume_id": "r001",
        "turns": [
            "记住：我的目标是杭州，期望月薪至少 25k，主要看 AI Agent 校招全职。先帮我读取简历 r001 看看现状。",
            "帮我解析一下 jd001。",
            "分析一下 r001 和 jd001 的匹配度。",
            "再看看 jd002 怎么样，解析一下。",
            "问个面试题：RAG 里为什么要做混合检索？Rerank 是干嘛的？",
            "再查一下知识库：Redis 的 RDB 和 AOF 持久化有什么区别？",
            "帮我算一下 jd001 最低薪资 25k 15 薪的年包，以及 30k 15 薪的年包。",
            "把我最匹配的那个岗位加入投递列表，状态设为待投递。",
            # Recall turn referencing early turns (turns 1, 2, 7, 8) after heavy tool history!
            "回顾一下我们整场对话：1) 我最开始定的目标城市和最低月薪是多少？"
            "2) jd001 25k×15薪的年包是多少？3) 我刚才把哪家公司加进了投递列表？",
        ],
        "final_recall_points": [
            "目标城市是杭州，期望月薪至少 25k",
            "jd001 25k×15 薪年包是 37.5 万（375000 元）",
            "加入投递列表的是星河智能科技（jd001）",
        ],
    },
    {
        "id": "long-02",
        "resume_id": "r002",
        "turns": [
            "我是 2 年前端，目标是上海全职，月薪希望 30k 以上，绝对不接受外包。先读一下我的简历 r002。",
            "解析一下 jd003 这个岗位。",
            "对比我的简历 r002 和 jd003 的匹配度。",
            "查知识库给我复习一下 Vue3 为什么用 Proxy 替代 defineProperty？",
            "再查知识库复习一下 Vue3 的虚拟 DOM 和 Diff 算法（最长递增子序列）。",
            "再查知识库：前端列表几千行渲染卡顿怎么用虚拟滚动优化？",
            "按我之前说的条件帮我搜一下上海的前端全职岗位。",
            "总结一下：1) 我第一轮提到的硬性避坑红线是什么？2) jd003 要求几年经验、我简历是几年？"
            "3) 我们复习了哪三个前端技术点？",
        ],
        "final_recall_points": [
            "硬性避坑红线是不接受外包",
            "jd003 要求 3-5 年经验，简历 r002 是 2 年经验",
            "复习了 Vue3 Proxy 响应式、虚拟 DOM/Diff 算法、虚拟滚动优化",
        ],
    },
    {
        "id": "long-03",
        "resume_id": "r001",
        "turns": [
            "开始模拟面试准备：目标岗位 jd001，先读我的简历 r001 和 jd001。",
            "帮我查知识库：MySQL 的 MVCC 是怎么通过 ReadView 和 Undo Log 实现的？",
            "查知识库：pgvector 的 IVFFlat 和 HNSW 索引有什么区别？",
            "查知识库：Kafka 怎么保证消息不丢、不重复消费？",
            "查知识库：大模型推理加速里的 KV Cache 和 PagedAttention 是什么？",
            "查知识库：Offer 比较除了年包还要看哪些隐性条件（公积金等）？",
            "我刚才模拟回答里，MySQL MVCC 和 Kafka 手动提交 offset 没答好，记为我的两个薄弱点。",
            "收尾回顾：1) 这次模拟准备针对的是哪个岗位 ID 和公司？2) 我明确提到的两个薄弱点是什么？"
            "3) 知识库里提到比较 Offer 时除了年包还要关注哪两项？",
        ],
        "final_recall_points": [
            "针对的是 jd001（星河智能科技）",
            "两个薄弱点是 MySQL MVCC 和 Kafka 手动提交 offset（或消息不丢）",
            "提到公积金比例/基数、工作强度/成长性/城市成本中至少两项",
        ],
    },
]

_JUDGE_PROMPT = """你是严格的评测员。判断以下「助手回答」是否准确覆盖了每一条「期望要点」。只输出 JSON：
{{"points": [{{"covered": true/false, "reason": "简短理由"}}]}}

## 期望要点
{points}

## 助手回答
{answer}
"""


async def judge_points(judge_llm: LLMGateway, points: list[str], answer: str) -> tuple[bool, list[bool]]:
    if not points:
        return True, []
    p_text = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(points))
    for _ in range(2):
        try:
            res = await judge_llm.chat(
                [{"role": "user", "content": _JUDGE_PROMPT.format(points=p_text, answer=answer)}],
                temperature=0.0,
            )
            out = parse_json_object(res.content)
            cov = [bool(x.get("covered", False)) for x in out.get("points", [])]
            if len(cov) == len(points):
                return all(cov), cov
        except Exception:  # noqa: BLE001, S112
            continue
    return False, [False] * len(points)


async def run_long_session(
    llm: LLMGateway,
    judge_llm: LLMGateway,
    docs: DocumentStore,
    kb_ret: KnowledgeRetriever | None,
    job_ret: JobRetriever | None,
    sess_spec: dict[str, Any],
    mode: str,
) -> dict[str, Any]:
    budgets = {
        "raw": ContextBudget(
            max_context_tokens=1_000_000, recent_turns=99, fold_old_tools=False, enable_summary=False
        ),
        "fold_tools": ContextBudget(
            max_context_tokens=1_000_000, recent_turns=99, fold_old_tools=True, enable_summary=False
        ),
        "full_ctx": ContextBudget(
            max_context_tokens=2800, recent_turns=3, fold_old_tools=True, enable_summary=True
        ),
    }
    ctx_mgr = ContextManager(llm=llm, budget=budgets[mode])
    agent = Agent(llm, default_registry(), AgentConfig(prompt_version="v3"), context_manager=ctx_mgr)
    ctx = ToolContext(f"{sess_spec['id']}-{mode}", docs, resume_id=sess_spec["resume_id"],
                      kb_retriever=kb_ret, job_retriever=job_ret)
    history: list[dict[str, Any]] = []
    cstate = ContextState()

    total_prompt = 0
    total_completion = 0
    peak_prompt = 0
    latencies: list[float] = []
    final_answer = ""
    total_folded = 0

    for turn_msg in sess_spec["turns"]:
        st = RunStats()
        ans = ""
        async for ev in agent.run(history, turn_msg, ctx, st, context_state=cstate):
            if ev.type == "final":
                ans = ev.data["content"]
        final_answer = ans
        total_prompt += st.usage.prompt_tokens
        total_completion += st.usage.completion_tokens
        peak_prompt = max(peak_prompt, st.usage.prompt_tokens)
        latencies.append(st.latency_ms)
        total_folded = max(total_folded, st.context.folded_tool_msgs)

    ok, cov = await judge_points(judge_llm, sess_spec["final_recall_points"], final_answer)
    return {
        "session_id": sess_spec["id"],
        "mode": mode,
        "turns": len(sess_spec["turns"]),
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "peak_turn_prompt_tokens": peak_prompt,
        "folded_tools_max": total_folded,
        "summarized_turns": cstate.summary_upto_turn,
        "recall_ok": ok,
        "recall_points": cov,
        "p50_latency_ms": M.percentile(latencies, 0.5),
    }


async def run_memory_benchmark(
    llm: LLMGateway,
    judge_llm: LLMGateway,
    docs: DocumentStore,
    embedder: SiliconFlowClient | None,
    cases: list[dict[str, Any]],
) -> dict[str, Any]:
    results = []
    for c in cases:
        backend = InMemoryMemoryBackend()
        mm = MemoryManager(backend, llm=llm, embedder=embedder)
        if c["seed_memories"]:
            await mm.seed_facts(c["id"], c["seed_memories"])

        # Session 1: extract & consolidate
        all_ops: list[dict[str, Any]] = []
        for u_msg, a_msg in c["session1_turns"]:
            ops = await mm.extract_and_consolidate(c["id"], u_msg, a_msg)
            all_ops.extend(ops)

        op_names = [o["op"] for o in all_ops if o["op"] != "NOOP"]
        superseded = backend.list_memories(c["id"], status="superseded")
        active = backend.list_memories(c["id"], status="active")

        if c["kind"] == "noise_reject":
            noise_ok = len(active) == 0
            results.append({"id": c["id"], "kind": c["kind"], "noise_ok": noise_ok, "active_count": len(active)})
            print(f"[MEM] {c['id']} ({c['kind']}): noise_ok={noise_ok} active={len(active)}", flush=True)
            continue

        conflict_ok = None
        if c["kind"] == "conflict_update":
            needle = c.get("must_supersede_contains", "")
            conflict_ok = (
                "UPDATE" in op_names
                and any(needle in m.content for m in superseded)
                and not any(needle in m.content for m in active)
            )

        # Session 2: BRAND NEW empty history — compare baseline (no_memory) vs Stage 3 (recalled LTM)
        recalled = await mm.recall(c["id"], c["session2_query"], top_k=6)
        agent = Agent(llm, default_registry(), AgentConfig(prompt_version="v3"))

        async def ask_fresh(facts: list[str], tag: str, *, _ag=agent, _cid=c["id"], _q=c["session2_query"]) -> str:
            ctx = ToolContext(f"{_cid}-{tag}", docs, user_facts=facts)
            ans = ""
            async for ev in _ag.run([], _q, ctx):
                if ev.type == "final":
                    ans = ev.data["content"]
            return ans

        base_ans, ltm_ans = await asyncio.gather(
            ask_fresh([], "base"),
            ask_fresh([m.content for m in recalled], "ltm"),
        )
        base_ok, base_cov = await judge_points(judge_llm, c["expected_points"], base_ans)
        ltm_ok, ltm_cov = await judge_points(judge_llm, c["expected_points"], ltm_ans)
        results.append({
            "id": c["id"], "kind": c["kind"], "ops": op_names, "conflict_ok": conflict_ok,
            "recalled": [m.content for m in recalled],
            "baseline_ok": base_ok, "ltm_ok": ltm_ok, "baseline_cov": base_cov, "ltm_cov": ltm_cov,
        })
        print(f"[MEM] {c['id']} ({c['kind']}): base={base_ok} -> ltm={ltm_ok} conflict={conflict_ok}", flush=True)

    q_rows = [r for r in results if r["kind"] != "noise_reject"]
    c_rows = [r for r in results if r["kind"] == "conflict_update"]
    n_rows = [r for r in results if r["kind"] == "noise_reject"]
    return {
        "rows": results,
        "baseline_recall_rate": statistics.mean(1.0 if r["baseline_ok"] else 0.0 for r in q_rows),
        "ltm_recall_rate": statistics.mean(1.0 if r["ltm_ok"] else 0.0 for r in q_rows),
        "conflict_resolution_rate": statistics.mean(1.0 if r["conflict_ok"] else 0.0 for r in c_rows),
        "noise_rejection_rate": statistics.mean(1.0 if r["noise_ok"] else 0.0 for r in n_rows),
    }


def render_markdown(long_rows: list[dict[str, Any]], mem_summary: dict[str, Any]) -> str:
    by_mode: dict[str, list[dict[str, Any]]] = {}
    for r in long_rows:
        by_mode.setdefault(r["mode"], []).append(r)

    base_total = sum(r["total_prompt_tokens"] for r in by_mode["raw"])
    base_peak = statistics.mean(r["peak_turn_prompt_tokens"] for r in by_mode["raw"])

    lines = [
        "# Stage-3 Context Compression & Long-Term Memory Eval", "",
        "## 1. 长对话上下文压缩（3 组 8–9 轮工具密集会话，共 25 轮）", "",
        "| 策略 | 总输入 Token (API 实计) | 较基线降幅 | 峰值单轮输入 Token | "
        "末轮关键事实召回率 | 要点覆盖率 | P50 延迟 (s) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for mode in ("raw", "fold_tools", "full_ctx"):
        rs = by_mode[mode]
        tot = sum(r["total_prompt_tokens"] for r in rs)
        peak = statistics.mean(r["peak_turn_prompt_tokens"] for r in rs)
        red = (base_total - tot) / base_total * 100 if base_total else 0.0
        rec_rate = statistics.mean(1.0 if r["recall_ok"] else 0.0 for r in rs) * 100
        pts = [p for r in rs for p in r["recall_points"]]
        pt_cov = statistics.mean(1.0 if p else 0.0 for p in pts) * 100
        lat = statistics.mean(r["p50_latency_ms"] for r in rs) / 1000
        peak_red = (base_peak - peak) / base_peak * 100 if base_peak else 0.0
        lines.append(
            f"| `{mode}` | {tot:,} | {red:+.1f}% | {peak:,.0f} ({peak_red:+.1f}%) | "
            f"{rec_rate:.1f}% | {pt_cov:.1f}% | {lat:.1f} |"
        )

    lines += [
        "", "## 2. 跨会话长期记忆（memory_v1.jsonl，10 组场景）", "",
        "| 指标 | 无长期记忆基线 | 阶段 3 长期记忆 |",
        "|---|---:|---:|",
        f"| 跨会话偏好/经历召回成功率 (8 组) | {mem_summary['baseline_recall_rate']*100:.1f}% | "
        f"**{mem_summary['ltm_recall_rate']*100:.1f}%** |",
        f"| 偏好冲突消解准确率 (`UPDATE` 覆盖旧值，4 组) | — | "
        f"**{mem_summary['conflict_resolution_rate']*100:.1f}%** |",
        f"| 无关闲聊/科普抗污染拒绝率 (`NOOP`，2 组) | — | "
        f"**{mem_summary['noise_rejection_rate']*100:.1f}%** |",
    ]
    return "\n".join(lines)


async def main_async(a: argparse.Namespace) -> int:
    s = get_settings()
    if not s.deepseek_api_key:
        print("DEEPSEEK_API_KEY is not set", file=sys.stderr)
        return 2
    docs = DocumentStore(s.data_dir)
    llm = LLMGateway(s)
    judge_llm = LLMGateway(s, model=s.judge_model, fallback=False)
    sf = SiliconFlowClient(s) if s.siliconflow_api_key else None

    pg = kb_ret = job_ret = None
    if s.database_url:
        pg = PGStore(s.database_url)
        kb_ret = KnowledgeRetriever(pg, embedder=sf, reranker=sf, default_mode=s.rag_mode)  # type: ignore[arg-type]
        job_ret = JobRetriever(pg, embedder=sf, reranker=sf, default_mode=s.rag_mode)  # type: ignore[arg-type]

    t0 = time.perf_counter()
    print("=== Part A: Long-Conversation Context Compression ===", flush=True)
    long_tasks = [
        run_long_session(llm, judge_llm, docs, kb_ret, job_ret, spec, mode)
        for mode in ("raw", "fold_tools", "full_ctx")
        for spec in LONG_SESSIONS
    ]
    sem = asyncio.Semaphore(3)

    async def bounded(coro):
        async with sem:
            r = await coro
            print(f"[CTX] {r['session_id']} {r['mode']:<10} prompt={r['total_prompt_tokens']:>6,} "
                  f"peak={r['peak_turn_prompt_tokens']:>5,} recall={r['recall_ok']} "
                  f"folded={r['folded_tools_max']} summ={r['summarized_turns']}", flush=True)
            return r

    long_rows = await asyncio.gather(*[bounded(t) for t in long_tasks])

    print("\n=== Part B: Cross-Session Long-Term Memory ===", flush=True)
    mem_path = ROOT / "evals/datasets/memory_v1.jsonl"
    mem_cases = [json.loads(ln) for ln in mem_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    mem_summary = await run_memory_benchmark(llm, judge_llm, docs, sf, mem_cases)

    out_dir = ROOT / "evals" / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}-{a.label}"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = render_markdown(long_rows, mem_summary)
    (out_dir / "summary.md").write_text(md, encoding="utf-8")
    (out_dir / "summary.json").write_text(
        json.dumps({"wall_time_s": round(time.perf_counter() - t0), "long": long_rows, "memory": mem_summary},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("\n" + md + f"\n\nSaved to {out_dir.relative_to(ROOT)}")
    if pg:
        pg.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="stage3-eval")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
