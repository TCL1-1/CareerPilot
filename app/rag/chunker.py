"""Chunking strategies and CJK+English tokenizer for RAG."""
from __future__ import annotations

import re
from dataclasses import dataclass

_WORD = re.compile(r"[a-zA-Z][a-zA-Z0-9_+#.-]*|\d+")
_HAN = re.compile(r"[\u4e00-\u9fff]+")
_HEADING = re.compile(r"^(#{1,3})\s+(.+)$", re.M)


def tokenize_zh_en(text: str) -> list[str]:
    """Tokenizer for BM25: lowercase English/code terms + Chinese unigrams & bigrams."""
    toks = [w.lower() for w in _WORD.findall(text)]
    for run in _HAN.findall(text):
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i:i + 2] for i in range(len(run) - 1))
            if len(run) <= 4:
                toks.append(run)
    return toks


def estimate_tokens(text: str) -> int:
    """Fast token estimate (~1.5 chars/token for Chinese, ~4 chars/token for ASCII)."""
    han = sum(len(m.group(0)) for m in _HAN.finditer(text))
    other = len(text) - han
    return max(1, int(han * 0.7 + other / 4))


@dataclass
class Chunk:
    doc_id: str
    chunk_index: int
    strategy: str
    heading: str
    content: str
    token_count: int


def chunk_fixed(doc_id: str, title: str, text: str, chunk_size: int = 450, overlap: int = 80) -> list[Chunk]:
    """Baseline fixed-size sliding window chunker."""
    body = text.strip()
    if not body:
        return []
    step = max(50, chunk_size - overlap)
    chunks: list[Chunk] = []
    pos = 0
    while pos < len(body):
        piece = body[pos:pos + chunk_size].strip()
        if piece:
            chunks.append(Chunk(doc_id, len(chunks), "fixed", title, piece, estimate_tokens(piece)))
        if pos + chunk_size >= len(body):
            break
        pos += step
    return chunks


def chunk_markdown(doc_id: str, title: str, text: str, max_chars: int = 550, overlap: int = 80) -> list[Chunk]:
    """Heading-aware recursive chunker that preserves document & section headings as context prefix."""
    sections = _split_by_headings(title, text)
    chunks: list[Chunk] = []
    for heading, body in sections:
        if not body.strip():
            continue
        prefix = f"【{title}】" if heading == title else f"【{title} > {heading}】"
        budget = max(150, max_chars - len(prefix) - 1)
        for piece in _split_paragraphs(body, budget, overlap):
            full = f"{prefix}\n{piece}"
            chunks.append(Chunk(doc_id, len(chunks), "markdown", heading, full, estimate_tokens(full)))
    return chunks


def chunk_document(doc_id: str, title: str, text: str, strategy: str = "markdown") -> list[Chunk]:
    if strategy == "fixed":
        return chunk_fixed(doc_id, title, text)
    if strategy == "markdown":
        return chunk_markdown(doc_id, title, text)
    raise ValueError(f"unknown chunk strategy: {strategy!r}")


def _split_by_headings(default_title: str, text: str) -> list[tuple[str, str]]:
    matches = list(_HEADING.finditer(text))
    if not matches:
        return [(default_title, text.strip())]
    sections: list[tuple[str, str]] = []
    preamble = text[:matches[0].start()].strip()
    if preamble:
        sections.append((default_title, preamble))
    for i, m in enumerate(matches):
        heading = m.group(2).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if body:
            sections.append((heading, body))
    return sections or [(default_title, text.strip())]


def _split_paragraphs(text: str, max_chars: int, overlap: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    out: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > max_chars:
            if buf:
                out.append(buf)
                buf = ""
            step = max(50, max_chars - overlap)
            for i in range(0, len(p), step):
                part = p[i:i + max_chars].strip()
                if part:
                    out.append(part)
                if i + max_chars >= len(p):
                    break
        elif not buf:
            buf = p
        elif len(buf) + 2 + len(p) <= max_chars:
            buf = f"{buf}\n\n{p}"
        else:
            out.append(buf)
            tail = buf[-overlap:].strip() if overlap > 0 and len(buf) > overlap else ""
            buf = f"{tail}\n\n{p}" if tail and len(tail) + 2 + len(p) <= max_chars else p
    if buf:
        out.append(buf)
    return out
