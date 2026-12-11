"""Lightweight Model Context Protocol (MCP) Server over stdio (JSON-RPC 2.0, 2024-11-05).

Provides deterministic career tools that complement CareerPilot's built-in tools:
  - calc_net_salary: exact China progressive income tax & social insurance / housing fund breakdown
  - analyze_resume_keywords: deterministic ATS technical keyword coverage between resume and JD

Run directly (communicates via NDJSON over stdin/stdout):
    uv run python scripts/mcp_career_server.py
"""
from __future__ import annotations

import json
import re
import sys
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "careerpilot-mcp-tools", "version": "1.0.0"}

# City social security & housing fund caps (CNY/month, approximate 2025/2026 mainstream standards)
CITY_PARAMS: dict[str, dict[str, float]] = {
    "北京": {"social_cap": 35283.0, "housing_cap": 35283.0, "social_rate": 0.105, "default_housing_rate": 0.12},
    "上海": {"social_cap": 36921.0, "housing_cap": 36921.0, "social_rate": 0.105, "default_housing_rate": 0.07},
    "杭州": {"social_cap": 24930.0, "housing_cap": 40694.0, "social_rate": 0.105, "default_housing_rate": 0.12},
    "深圳": {"social_cap": 27501.0, "housing_cap": 43659.0, "social_rate": 0.105, "default_housing_rate": 0.10},
    "广州": {"social_cap": 27501.0, "housing_cap": 40758.0, "social_rate": 0.105, "default_housing_rate": 0.10},
    "成都": {"social_cap": 22555.0, "housing_cap": 29353.0, "social_rate": 0.105, "default_housing_rate": 0.10},
}

# China comprehensive annual income tax brackets: (upper_bound, rate, quick_deduction)
ANNUAL_TAX_BRACKETS = [
    (36000.0, 0.03, 0.0),
    (144000.0, 0.10, 2520.0),
    (300000.0, 0.20, 16920.0),
    (420000.0, 0.25, 31920.0),
    (660000.0, 0.30, 52920.0),
    (960000.0, 0.35, 85920.0),
    (float("inf"), 0.45, 181920.0),
]

# China separate annual bonus tax brackets (divided by 12 to pick bracket)
BONUS_MONTHLY_BRACKETS = [
    (3000.0, 0.03, 0.0),
    (12000.0, 0.10, 210.0),
    (25000.0, 0.20, 1410.0),
    (35000.0, 0.25, 2660.0),
    (55000.0, 0.30, 4410.0),
    (80000.0, 0.35, 7160.0),
    (float("inf"), 0.45, 15160.0),
]

# Curated technical / hiring keyword vocabulary for deterministic ATS analysis
TECH_KEYWORDS = [
    "Python", "Java", "Go", "Golang", "C++", "TypeScript", "JavaScript", "Rust", "SQL", "Scala",
    "FastAPI", "Flask", "Django", "Spring Boot", "Vue3", "Vue", "React", "Next.js", "Node.js",
    "PyTorch", "TensorFlow", "vLLM", "LangChain", "LangGraph", "AutoGen", "LlamaIndex",
    "RAG", "LLM", "Agent", "Function Calling", "Prompt", "MCP", "LoRA", "SFT", "RLHF", "Embedding",
    "Rerank", "BM25", "FAISS", "Milvus", "pgvector", "Elasticsearch",
    "PostgreSQL", "MySQL", "Redis", "MongoDB", "Kafka", "RabbitMQ", "ClickHouse", "Hive", "Spark", "Airflow",
    "Docker", "Kubernetes", "K8s", "Linux", "Git", "CI/CD", "gRPC", "Nginx", "Caddy", "Prometheus",
    "Langfuse", "OpenTelemetry", "qiankun", "微前端", "微服务", "高并发", "分布式", "性能优化", "评测",
]


def _progressive_tax(taxable: float) -> float:
    if taxable <= 0:
        return 0.0
    for bound, rate, qd in ANNUAL_TAX_BRACKETS:
        if taxable <= bound:
            return round(taxable * rate - qd, 2)
    return 0.0


def _bonus_tax(bonus: float) -> float:
    if bonus <= 0:
        return 0.0
    avg = bonus / 12.0
    for bound, rate, qd in BONUS_MONTHLY_BRACKETS:
        if avg <= bound:
            return round(bonus * rate - qd, 2)
    return 0.0


def calc_net_salary(
    monthly_base: float,
    months: float = 12.0,
    city: str = "杭州",
    housing_fund_rate: float | None = None,
    special_deduction_monthly: float = 1500.0,
    annual_bonus_separate: bool = True,
) -> dict[str, Any]:
    """Calculate China net salary, income tax, and social/housing fund breakdown."""
    if monthly_base <= 0 or months <= 0:
        raise ValueError("monthly_base 和 months 必须大于 0")
    params = CITY_PARAMS.get(city, CITY_PARAMS["杭州"])
    hf_rate = params["default_housing_rate"] if housing_fund_rate is None else max(0.05, min(0.12, housing_fund_rate))
    social_base = min(monthly_base, params["social_cap"])
    housing_base = min(monthly_base, params["housing_cap"])

    monthly_social_personal = round(social_base * params["social_rate"], 2)
    monthly_housing_personal = round(housing_base * hf_rate, 2)
    annual_social_personal = round(monthly_social_personal * 12, 2)
    annual_housing_personal = round(monthly_housing_personal * 12, 2)
    annual_housing_company = annual_housing_personal  # 1:1 employer match

    base_months = min(months, 12.0)
    bonus_months = max(0.0, months - 12.0)
    gross_salary_12m = round(monthly_base * base_months, 2)
    gross_bonus = round(monthly_base * bonus_months, 2)
    gross_annual = round(gross_salary_12m + gross_bonus, 2)

    annual_deductions = 60000.0 + annual_social_personal + annual_housing_personal + special_deduction_monthly * 12.0
    if annual_bonus_separate and gross_bonus > 0:
        salary_tax = _progressive_tax(gross_salary_12m - annual_deductions)
        bonus_tax = _bonus_tax(gross_bonus)
        annual_tax = round(salary_tax + bonus_tax, 2)
    else:
        salary_tax = _progressive_tax(gross_annual - annual_deductions)
        bonus_tax = 0.0
        annual_tax = salary_tax

    net_annual_cash = round(gross_annual - annual_social_personal - annual_housing_personal - annual_tax, 2)
    total_with_hf = round(net_annual_cash + annual_housing_personal + annual_housing_company, 2)

    return {
        "city": city if city in CITY_PARAMS else f"{city}(按杭州标准估算)",
        "gross_annual": gross_annual,
        "gross_bonus": gross_bonus,
        "housing_fund_rate": hf_rate,
        "personal_social_annual": annual_social_personal,
        "personal_housing_fund_annual": annual_housing_personal,
        "company_housing_fund_annual": annual_housing_company,
        "annual_tax": annual_tax,
        "tax_mode": "年终奖单独计税" if (annual_bonus_separate and gross_bonus > 0) else "综合所得合并计税",
        "net_annual_cash": net_annual_cash,
        "net_monthly_avg_cash": round(net_annual_cash / 12.0, 2),
        "total_package_with_housing_fund": total_with_hf,
        "effective_tax_rate": round(annual_tax / gross_annual, 4),
    }


def _extract_keywords(text: str) -> list[str]:
    found: list[str] = []
    lower = text.lower()
    for kw in TECH_KEYWORDS:
        kw_low = kw.lower()
        if re.fullmatch(r"[a-z0-9.+#/-]+", kw_low):
            pattern = rf"(?<![a-z0-9_]){re.escape(kw_low)}(?![a-z0-9_])"
            if re.search(pattern, lower):
                found.append(kw)
        elif kw_low in lower:
            found.append(kw)
    return found


def analyze_resume_keywords(resume_text: str, jd_text: str) -> dict[str, Any]:
    """Compute deterministic keyword coverage between a resume and a JD."""
    jd_kws = _extract_keywords(jd_text)
    res_kws = set(_extract_keywords(resume_text))
    matched = [k for k in jd_kws if k in res_kws]
    missing = [k for k in jd_kws if k not in res_kws]
    rate = round(len(matched) / len(jd_kws), 4) if jd_kws else 1.0
    if rate >= 0.75:
        advice = "关键词覆盖度较高，可重点突出项目量化指标与架构深挖。"
    elif rate >= 0.45:
        advice = "关键词覆盖度中等，建议仅针对真实掌握的缺失词调整简历表述，未掌握的列为学习计划。"
    else:
        advice = "关键词覆盖度偏低，存在明显技术栈差距，建议谨慎评估投递优先级或先补齐核心技能。"
    return {
        "coverage_rate": rate,
        "matched_count": len(matched),
        "total_jd_keywords": len(jd_kws),
        "matched_keywords": matched,
        "missing_keywords": missing,
        "ats_advice": advice,
    }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "calc_net_salary",
        "description": (
            "精确计算中国税后年包与月均到手现金（按城市五险一金比例上限与 7 级累进个税，"
            "含个人/公司双边公积金明细）。涉及税后收入、五险一金或个税计算时调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "monthly_base": {"type": "number", "description": "月薪（元），如 25k 传 25000"},
                "months": {"type": "number", "description": "每年发放月数，默认 12", "default": 12},
                "city": {
                    "type": "string", "description": "城市：北京/上海/杭州/深圳/广州/成都，默认杭州", "default": "杭州",
                },
                "housing_fund_rate": {"type": "number", "description": "公积金个人比例(0.05-0.12)，可选"},
                "special_deduction_monthly": {
                    "type": "number", "description": "每月专项附加扣除（元，如租房 1500）", "default": 1500,
                },
                "annual_bonus_separate": {
                    "type": "boolean", "description": "年终奖是否单独计税，默认 true", "default": True,
                },
            },
            "required": ["monthly_base"],
            "additionalProperties": False,
        },
    },
    {
        "name": "analyze_resume_keywords",
        "description": "对简历文本与岗位 JD 文本进行确定性 ATS 关键词覆盖率分析，输出命中词、缺失词与覆盖率。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resume_text": {"type": "string", "description": "简历正文文本"},
                "jd_text": {"type": "string", "description": "岗位 JD 正文文本"},
            },
            "required": ["resume_text", "jd_text"],
            "additionalProperties": False,
        },
    },
]

HANDLERS = {
    "calc_net_salary": calc_net_salary,
    "analyze_resume_keywords": analyze_resume_keywords,
}


def handle_request(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = HANDLERS.get(name)
        if fn is None:
            return ok({"content": [{"type": "text", "text": f"Unknown MCP tool: {name}"}], "isError": True})
        try:
            res = fn(**args)
            return ok({"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "isError": False})
        except Exception as e:  # noqa: BLE001
            return ok({"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True})

    if req_id is None:
        return None
    return err(-32601, f"Method not found: {method}")


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}}
        else:
            resp = handle_request(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
