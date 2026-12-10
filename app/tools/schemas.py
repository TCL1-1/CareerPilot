"""Pydantic schemas for structured outputs (JD profile, match report)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class JobProfile(BaseModel):
    title: str = Field(description="岗位名称")
    company: str | None = Field(None, description="公司名")
    city: str | None = Field(None, description="工作城市")
    job_type: Literal["全职", "实习", "兼职"] = Field("全职", description="岗位类型")
    salary_min_k: float | None = Field(None, description="月薪下限，单位 k（千元）")
    salary_max_k: float | None = Field(None, description="月薪上限，单位 k（千元）")
    salary_months: float | None = Field(None, description="一年发放的薪资月数，如 15 薪填 15")
    daily_wage: float | None = Field(None, description="日薪（元/天），实习岗位常用")
    education: str | None = Field(None, description="最低学历要求，如 大专/本科/硕士/博士")
    min_years: float | None = Field(None, description="最低工作年限；应届/不限填 0")
    max_years: float | None = Field(None, description="最高工作年限，没有则留空")
    required_skills: list[str] = Field(default_factory=list, description="必备技能")
    bonus_skills: list[str] = Field(default_factory=list, description="加分项")
    responsibilities: list[str] = Field(default_factory=list, description="主要职责")
    hidden_requirements: list[str] = Field(default_factory=list, description="JD 未明说但可推断的要求")


class MatchReport(BaseModel):
    job_id: str | None = Field(None, description="岗位 ID（如有）")
    resume_id: str | None = Field(None, description="简历 ID（如有）")
    score: int = Field(ge=0, le=100, description="匹配度 0-100；不满足硬性要求（学历/年限等）时应显著降低")
    unmet_hard_requirements: list[str] = Field(default_factory=list, description="未满足的硬性要求")
    strengths: list[str] = Field(default_factory=list, description="匹配的优势")
    gaps: list[str] = Field(default_factory=list, description="差距")
    suggestions: list[str] = Field(default_factory=list, description="改进建议")
