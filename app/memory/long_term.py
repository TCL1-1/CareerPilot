"""Long-term memory: extraction, conflict resolution (ADD/UPDATE/NOOP), semantic+recency recall, forgetting."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from rank_bm25 import BM25Okapi

from app.llm import LLM, parse_json_object
from app.rag.chunker import tokenize_zh_en
from app.rag.embeddings import Embedder
from app.rag.retriever import cosine_similarity

log = logging.getLogger(__name__)

MemoryType = Literal["preference", "profile", "episodic"]
MemoryStatus = Literal["active", "superseded", "archived"]


@dataclass
class MemoryRecord:
    id: int
    user_id: str
    mem_type: str  # preference | profile | episodic
    key_topic: str
    content: str
    importance: float = 0.7
    status: str = "active"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_accessed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    embedding: list[float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "mem_type": self.mem_type,
            "key_topic": self.key_topic,
            "content": self.content,
            "importance": round(self.importance, 2),
            "status": self.status,
            "updated_at": self.updated_at.isoformat(timespec="seconds"),
        }


class MemoryBackend(Protocol):
    def list_memories(self, user_id: str, status: str = "active") -> list[MemoryRecord]: ...
    def add_memory(self, rec: MemoryRecord) -> MemoryRecord: ...
    def supersede_memory(self, mem_id: int) -> None: ...
    def archive_memory(self, mem_id: int) -> None: ...
    def delete_memory(self, mem_id: int) -> bool: ...
    def touch_memories(self, mem_ids: list[int]) -> None: ...
    def vector_search_memories(
        self, user_id: str, query_vec: list[float], top_k: int
    ) -> list[tuple[MemoryRecord, float]]: ...


class InMemoryMemoryBackend:
    """Zero-dependency long-term memory backend for tests and offline evaluation."""

    def __init__(self, initial: list[MemoryRecord] | None = None):
        self._items: dict[int, MemoryRecord] = {}
        self._next_id = 1
        for m in initial or []:
            self.add_memory(m)

    def list_memories(self, user_id: str, status: str = "active") -> list[MemoryRecord]:
        return sorted(
            [m for m in self._items.values() if m.user_id == user_id and (status == "all" or m.status == status)],
            key=lambda x: (-x.importance, -x.id),
        )

    def add_memory(self, rec: MemoryRecord) -> MemoryRecord:
        now = datetime.now(UTC)
        mid = rec.id if rec.id > 0 and rec.id not in self._items else self._next_id
        self._next_id = max(self._next_id, mid + 1)
        stored = MemoryRecord(
            id=mid, user_id=rec.user_id, mem_type=rec.mem_type, key_topic=rec.key_topic,
            content=rec.content, importance=rec.importance, status=rec.status,
            created_at=rec.created_at or now, updated_at=now, last_accessed_at=rec.last_accessed_at or now,
            embedding=rec.embedding,
        )
        self._items[mid] = stored
        return stored

    def supersede_memory(self, mem_id: int) -> None:
        if m := self._items.get(mem_id):
            m.status = "superseded"
            m.updated_at = datetime.now(UTC)

    def archive_memory(self, mem_id: int) -> None:
        if m := self._items.get(mem_id):
            m.status = "archived"
            m.updated_at = datetime.now(UTC)

    def delete_memory(self, mem_id: int) -> bool:
        return self._items.pop(mem_id, None) is not None

    def touch_memories(self, mem_ids: list[int]) -> None:
        now = datetime.now(UTC)
        for mid in mem_ids:
            if m := self._items.get(mid):
                m.last_accessed_at = now

    def vector_search_memories(
        self, user_id: str, query_vec: list[float], top_k: int
    ) -> list[tuple[MemoryRecord, float]]:
        cands = [m for m in self._items.values() if m.user_id == user_id and m.status == "active" and m.embedding]
        scored = [(m, cosine_similarity(query_vec, m.embedding)) for m in cands if m.embedding is not None]
        scored.sort(key=lambda x: -x[1])
        return scored[:top_k]


_CONSOLIDATE_PROMPT = (
    "你是求职助手的长期记忆管理器。分析「最新对话」中是否包含值得跨会话长期记住的用户信息，"
    "并与「已有记忆」对比决定操作。\n\n"
    "## 值得记住的三类信息\n"
    "1. `preference`（求职偏好）：目标城市/base、期望薪资、求职性质（实习/全职/兼职）、目标岗位方向、公司偏好等；\n"
    "2. `profile`（个人画像）：学历、毕业届次、工作年限、核心技术栈、主要项目方向等；\n"
    "3. `episodic`（求职经历与薄弱点）：模拟面试暴露的知识薄弱点、某公司的面试进展结论等。\n\n"
    "## 不值得记住的内容（忽略，返回空列表）\n"
    "- 通用技术问答（如“Redis RDB 和 AOF 区别”）、一次性问候、临时粘贴的 JD 原文细节、尚未确认的猜测。\n\n"
    "## 已有活跃记忆\n{existing}\n\n"
    "## 最新对话\nUser: {user_msg}\nAssistant: {assistant_msg}\n\n"
    "## 规则\n"
    "- 若新信息与某条已有记忆语义相同或已被包含：不要重复添加；\n"
    "- 若新信息**更新或推翻**了某条已有记忆（如期望城市从杭州改为上海、期望薪资上调）："
    "输出 `op=\"UPDATE\"` 并填写对应的 `target_id`；\n"
    "- 若为全新的长期事实：输出 `op=\"ADD\"`；\n"
    "- `topic` 使用简短规范的中文主题名（如“期望城市”“期望薪资”“技术栈”“工作年限”“面试薄弱点”）；\n"
    "- `content` 写成简洁第三人称事实句（如“用户期望城市：上海”）；\n"
    "- `importance` 取 0.3–1.0（核心偏好 0.85–0.95，个人画像 0.75–0.85，单次经历 0.55–0.75）。\n\n"
    "只输出一个 JSON 对象，不要输出其他内容：\n"
    "{{\"actions\": [{{\"op\": \"ADD\" | \"UPDATE\", \"target_id\": int | null, "
    "\"type\": \"preference\" | \"profile\" | \"episodic\", "
    "\"topic\": \"...\", \"content\": \"...\", \"importance\": 0.85}}]}}\n"
)


def _norm_topic(s: str) -> str:
    return s.strip().lower().replace(" ", "")


class MemoryManager:
    def __init__(self, backend: MemoryBackend, llm: LLM | None = None, embedder: Embedder | None = None):
        self.backend = backend
        self.llm = llm
        self.embedder = embedder

    async def seed_facts(self, user_id: str, facts: list[str]) -> list[MemoryRecord]:
        """Load pre-defined user facts (e.g. from eval fixtures) into the memory backend."""
        records: list[MemoryRecord] = []
        vecs = await self.embedder.embed(facts) if (self.embedder and facts) else [None] * len(facts)
        for fact, vec in zip(facts, vecs, strict=True):
            topic = fact.split("：", 1)[0].split(":", 1)[0].replace("用户", "").strip()[:20] or "偏好"
            rec = self.backend.add_memory(MemoryRecord(
                id=0, user_id=user_id, mem_type="preference", key_topic=topic,
                content=fact.strip(), importance=0.85, embedding=vec,
            ))
            records.append(rec)
        return records

    async def recall(self, user_id: str, query: str, top_k: int = 6) -> list[MemoryRecord]:
        """Composite retrieval: semantic similarity + recency decay + importance + preference guarantee."""
        active = self.backend.list_memories(user_id, status="active")
        if not active:
            return []

        sim_by_id: dict[int, float] = {}
        if self.embedder is not None:
            try:
                q_vec = (await self.embedder.embed([query]))[0]
                for m, s in self.backend.vector_search_memories(user_id, q_vec, top_k=max(top_k * 2, 12)):
                    sim_by_id[m.id] = max(0.0, min(1.0, (s + 1.0) / 2.0))
            except Exception as e:  # noqa: BLE001
                log.warning("memory vector search failed, falling back to BM25: %s", e)

        if not sim_by_id:
            corpus = [tokenize_zh_en(f"{m.key_topic} {m.content}") for m in active]
            bm25 = BM25Okapi(corpus)
            q_toks = tokenize_zh_en(query)
            if q_toks:
                scores = bm25.get_scores(q_toks)
                mx = max(scores) if len(scores) else 0.0
                for m, sc in zip(active, scores, strict=True):
                    sim_by_id[m.id] = float(sc / mx) if mx > 0 else 0.0

        now = datetime.now(UTC)
        scored: list[tuple[float, MemoryRecord]] = []
        for m in active:
            days = max(0.0, (now - m.last_accessed_at).total_seconds() / 86400.0)
            recency = math.exp(-0.03 * days)
            sim = sim_by_id.get(m.id, 0.0)
            # Core preferences receive a gentle floor so short questions ("哪个更适合我?") still see them
            pref_boost = 0.12 if m.mem_type == "preference" and m.importance >= 0.8 else 0.0
            total = 0.55 * sim + 0.25 * recency + 0.20 * m.importance + pref_boost
            scored.append((total, m))

        scored.sort(key=lambda x: -x[0])
        chosen = [m for _, m in scored[:top_k]]
        self.backend.touch_memories([m.id for m in chosen])
        return chosen

    async def extract_and_consolidate(
        self, user_id: str, user_msg: str, assistant_msg: str
    ) -> list[dict[str, Any]]:
        """Extract durable facts from a turn and resolve conflicts (ADD / UPDATE / NOOP)."""
        if self.llm is None or not user_msg.strip():
            return []
        active = self.backend.list_memories(user_id, status="active")
        existing_text = (
            "\n".join(f"- [id={m.id}] ({m.mem_type} / {m.key_topic}) {m.content}" for m in active)
            if active else "（无）"
        )
        prompt = _CONSOLIDATE_PROMPT.format(
            existing=existing_text,
            user_msg=user_msg[:1500],
            assistant_msg=assistant_msg[:1500],
        )
        try:
            res = await self.llm.chat([{"role": "user", "content": prompt}], temperature=0.0)
            payload = parse_json_object(res.content)
        except Exception as e:  # noqa: BLE001
            log.warning("memory extraction failed: %s", e)
            return []

        actions = payload.get("actions") or []
        if not isinstance(actions, list) or not actions:
            return []

        return await self.apply_actions(user_id, actions)

    async def apply_actions(self, user_id: str, actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Apply ADD / UPDATE actions with duplicate suppression & topic-level conflict superseding."""
        active = self.backend.list_memories(user_id, status="active")
        by_id = {m.id: m for m in active}
        by_norm_content = {m.content.strip().lower(): m for m in active}
        by_pref_topic = {_norm_topic(m.key_topic): m for m in active if m.mem_type == "preference" and m.key_topic}

        clean_actions = [a for a in actions if isinstance(a, dict) and str(a.get("content", "")).strip()]
        contents = [str(a["content"]).strip() for a in clean_actions]
        vecs = await self.embedder.embed(contents) if (self.embedder and contents) else [None] * len(contents)

        applied: list[dict[str, Any]] = []
        for a, vec in zip(clean_actions, vecs, strict=True):
            op = str(a.get("op", "ADD")).upper()
            mtype = str(a.get("type", "preference"))
            if mtype not in {"preference", "profile", "episodic"}:
                mtype = "preference"
            topic = str(a.get("topic", "")).strip()[:32]
            content = str(a["content"]).strip()
            importance = max(0.1, min(1.0, float(a.get("importance", 0.75))))
            target_id = a.get("target_id")

            # Exact duplicate -> NOOP
            if content.lower() in by_norm_content:
                applied.append({"op": "NOOP", "content": content})
                continue

            # Explicit UPDATE or automatic same-topic preference conflict resolution
            superseded_id: int | None = None
            if op == "UPDATE" and isinstance(target_id, int) and target_id in by_id:
                superseded_id = target_id
            elif mtype == "preference" and topic and _norm_topic(topic) in by_pref_topic:
                superseded_id = by_pref_topic[_norm_topic(topic)].id

            if superseded_id is not None:
                self.backend.supersede_memory(superseded_id)

            new_rec = self.backend.add_memory(MemoryRecord(
                id=0, user_id=user_id, mem_type=mtype, key_topic=topic,
                content=content, importance=importance, embedding=vec,
            ))
            by_norm_content[content.lower()] = new_rec
            if mtype == "preference" and topic:
                by_pref_topic[_norm_topic(topic)] = new_rec
            applied.append({
                "op": "UPDATE" if superseded_id is not None else "ADD",
                "id": new_rec.id,
                "superseded_id": superseded_id,
                "topic": topic,
                "content": content,
            })
        return applied

    def decay_and_prune(self, user_id: str, max_idle_days: int = 45, min_importance: float = 0.45) -> int:
        """Archive low-importance memories that have not been accessed for ``max_idle_days``."""
        now = datetime.now(UTC)
        archived = 0
        for m in self.backend.list_memories(user_id, status="active"):
            idle_days = (now - m.last_accessed_at).total_seconds() / 86400.0
            if idle_days >= max_idle_days and m.importance < min_importance:
                self.backend.archive_memory(m.id)
                archived += 1
        return archived
