"""Document parsing (PDF / DOCX / Markdown / TXT), PII masking, and hashing."""
from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Any

_PHONE = re.compile(r"(?<!\d)(1[3-9]\d)([-\s]?\d{4}[-\s]?)(\d{4})(?!\d)")
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".md", ".txt"}


def parse_document(filename: str, data: bytes) -> str:
    """Extract clean UTF-8 text from PDF, DOCX, Markdown, or plain text bytes."""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"不支持的文件格式 {ext!r}，支持：{sorted(SUPPORTED_EXTENSIONS)}")

    if ext in {".md", ".txt"}:
        text = _decode_text(data)
    elif ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(p for p in pages if p)
    elif ext == ".docx":
        import docx

        doc = docx.Document(io.BytesIO(data))
        parts: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for tbl in doc.tables:
            for row in tbl.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        text = "\n".join(parts)
    else:  # pragma: no cover
        raise ValueError(f"unsupported extension: {ext}")

    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ValueError("未能从文件中提取到文本内容（如果是扫描版 PDF，请先 OCR 或转为文字版）")
    return text


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def mask_pii(text: str) -> str:
    """Mask Chinese mobile phone numbers and email addresses for privacy."""
    masked = _PHONE.sub(r"\1****\3", text)
    masked = _EMAIL.sub(lambda m: f"{m.group(1)}***{m.group(3)}", masked)
    return masked


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_CITIES = ("北京", "上海", "杭州", "深圳", "广州", "成都", "南京", "武汉", "苏州", "西安", "厦门", "重庆", "远程")
_CATEGORIES = [
    ("算法", ("算法", "rlhf", "sft", "lora", "pytorch", "transformer", "推荐系统", "nlp", "cv", "机器学习")),
    ("AI/大模型", ("agent", "llm", "rag", "大模型", "ai应用", "ai ", "prompt", "langchain", "多智能体")),
    ("前端", ("前端", "vue", "react", "typescript", "webpack", "vite", "小程序", "css")),
    ("数据", ("数仓", "数据开发", "flink", "spark", "hive", "airflow", "etl", "bi", "数据分析")),
    ("测试", ("测试", "qa", "自动化测试", "测开", "性能测试")),
    ("运维/Infra", ("运维", "sre", "devops", "kubernetes", "k8s", "云原生", "infra")),
    ("后端", ("后端", "python", "java", "go", "golang", "fastapi", "django", "spring", "微服务", "高并发")),
]


def _infer_category(title: str, full_text: str) -> str:
    """Prefer category signals in the job title; fall back to weighted body match."""
    t_low = title.lower()
    for cat, kws in _CATEGORIES:
        if any(kw in t_low for kw in kws):
            return cat
    b_low = full_text.lower()
    best_cat, best_hits = "其他", 0
    for cat, kws in _CATEGORIES:
        hits = sum(1 for kw in kws if kw in b_low)
        if hits > best_hits:
            best_cat, best_hits = cat, hits
    return best_cat


def infer_job_fields(text: str) -> dict[str, Any]:
    """Lightweight heuristic fallback to extract job metadata without an LLM call."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title = re.sub(r"^[#【\[]\s*|[】\]]$", "", lines[0])[:60] if lines else "未命名岗位"

    job_type = "全职"
    if "兼职" in text or "外包" in text:
        job_type = "兼职"
    elif "实习" in text or "元/天" in text or "每周到岗" in text:
        job_type = "实习"

    city = next((c for c in _CITIES if c in text), "")
    category = _infer_category(title, text)

    company = ""
    if m := re.search(r"(?:公司|企业)[：:]\s*([^\s｜|，,\n]{2,24})", text):
        company = m.group(1).strip("* ")

    salary_min_k = salary_max_k = salary_months = daily_wage = None
    if m := re.search(r"(\d+(?:\.\d+)?)\s*[-–~]\s*(\d+(?:\.\d+)?)\s*[kK]", text):
        salary_min_k, salary_max_k = float(m.group(1)), float(m.group(2))
    if m := re.search(r"(\d+(?:\.\d+)?)\s*薪", text):
        salary_months = float(m.group(1))
    if m := re.search(r"(\d+(?:\.\d+)?)\s*(?:元)?\s*/\s*天", text):
        daily_wage = float(m.group(1))

    education = next((e for e in ("博士", "硕士", "本科", "大专") if e in text), None)
    min_years = max_years = None
    if "应届" in text or "不限" in text or job_type == "实习":
        min_years = 0.0
    elif m := re.search(r"(\d+)\s*[-–~]\s*(\d+)\s*年", text):
        min_years, max_years = float(m.group(1)), float(m.group(2))
    elif m := re.search(r"(\d+)\s*年以上", text):
        min_years = float(m.group(1))

    return {
        "title": title, "company": company, "city": city, "job_type": job_type, "category": category,
        "salary_min_k": salary_min_k, "salary_max_k": salary_max_k, "salary_months": salary_months,
        "daily_wage": daily_wage, "education": education, "min_years": min_years, "max_years": max_years,
    }
