"""추출 스키마. Pydantic 모델이자 tool(record_extraction)의 input_schema 원본이다."""
from typing import Any

from pydantic import BaseModel, model_validator


class F(BaseModel):
    """덱에서 찾은 단일 값. found=false면 value는 null."""
    value: str | None
    pages: list[int]
    quote: str | None
    found: bool

    @model_validator(mode="after")
    def _check(self):
        if not self.found:
            # 못 찾은 값은 추측 흔적을 지운다
            self.value, self.pages, self.quote = None, [], None
        elif not self.value or not self.pages:
            raise ValueError("found=true인 필드에는 value와 pages(1부터 시작하는 페이지 번호)가 필요합니다.")
        return self


class FL(BaseModel):
    """덱에서 찾은 값의 목록."""
    value: list[str]
    pages: list[int]
    quote: str | None
    found: bool

    @model_validator(mode="after")
    def _check(self):
        if not self.found:
            self.value, self.pages, self.quote = [], [], None
        elif not self.value or not self.pages:
            raise ValueError("found=true인 목록 필드에는 value(1개 이상)와 pages가 필요합니다.")
        return self


class Company(BaseModel):
    name: F
    one_liner: F
    founded_year: F
    stage: F  # 예비/시드/프리A/시리즈A 이상
    industry: F


class Founder(BaseModel):
    name: F
    role: F
    background: F


class Team(BaseModel):
    founders: list[Founder]
    headcount: F
    key_hires: FL


class Problem(BaseModel):
    statement: F
    target_customer: F


class Solution(BaseModel):
    description: F
    key_features: FL


class Market(BaseModel):
    tam: F
    sam: F
    som: F
    calc_method: F  # 탑다운/바텀업/없음
    sources: FL


class BusinessModel(BaseModel):
    revenue_streams: FL
    pricing: F
    unit_economics: F  # CAC/LTV/마진 등 덱에 있는 것만


class Traction(BaseModel):
    revenue: F
    customers: F
    users: F
    pilots_loi: F
    growth_rate: F
    partnerships: FL


class Competition(BaseModel):
    competitors: FL
    differentiation: F


class Technology(BaseModel):
    core_tech: F
    tech_stack: FL
    trl_evidence: F  # 개발 단계를 보여주는 서술
    data_assets: F


class Patent(BaseModel):
    title: F
    status: F  # 출원/등록
    number: F


class IP(BaseModel):
    patents: list[Patent]
    other_ip: F


class Finance(BaseModel):
    funding_history: F
    ask_amount: F
    use_of_funds: F
    runway: F


class Claim(BaseModel):
    text: str
    page: int
    has_number: bool
    has_source: bool


class Extraction(BaseModel):
    company: Company
    team: Team
    problem: Problem
    solution: Solution
    market: Market
    business_model: BusinessModel
    traction: Traction
    competition: Competition
    technology: Technology
    ip: IP
    finance: Finance
    claims: list[Claim]


def _inline_refs(node: Any, defs: dict) -> Any:
    """$ref/$defs를 인라인으로 풀어 tool input_schema에 그대로 쓸 수 있게 한다."""
    if isinstance(node, dict):
        if "$ref" in node:
            return _inline_refs(defs[node["$ref"].split("/")[-1]], defs)
        return {k: _inline_refs(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_refs(v, defs) for v in node]
    return node


def extraction_json_schema() -> dict:
    schema = Extraction.model_json_schema()
    out = _inline_refs(schema, schema.get("$defs", {}))
    out.pop("title", None)
    return out


def iter_pages(ex: Extraction):
    """추출 결과 안의 모든 페이지 번호를 순회한다 (범위 검증용)."""
    def walk(obj):
        if isinstance(obj, (F, FL)):
            yield from obj.pages
        elif isinstance(obj, Claim):
            yield obj.page
        elif isinstance(obj, BaseModel):
            for name in type(obj).model_fields:
                yield from walk(getattr(obj, name))
        elif isinstance(obj, list):
            for v in obj:
                yield from walk(v)
    yield from walk(ex)


# ---------------- 2단계: 채점 출력 스키마 (tool: record_scores) ----------------
from typing import Literal

from pydantic import Field


class Evidence(BaseModel):
    page: int
    quote: str


class ItemScore(BaseModel):
    item_id: str
    score: int | None = Field(ge=1, le=5)
    status: Literal["scored", "insufficient_info"]
    rationale: str
    evidence: list[Evidence]
    confidence: Literal["high", "medium", "low"]
    follow_up_questions: list[str]

    @model_validator(mode="after")
    def _consistent(self):
        if self.status == "insufficient_info":
            self.score = None
        elif self.score is None:
            raise ValueError(f"{self.item_id}: status=scored인데 score가 null입니다. 근거를 댈 수 없으면 insufficient_info로 표시하세요.")
        return self


class ClaimVerdict(BaseModel):
    text: str
    page: int
    verdict: Literal["supported", "unsupported", "needs_external_check"]
    reason: str


class ScoreOutput(BaseModel):
    items: list[ItemScore]
    strengths: list[str] = Field(min_length=3, max_length=3)
    risks: list[str] = Field(min_length=3, max_length=3)
    claims: list[ClaimVerdict]
    interview_questions: list[str] = Field(min_length=5, max_length=10)


def score_json_schema(item_ids: list[str]) -> dict:
    """tool input_schema. item_id를 평가표의 항목 id로 제한한다."""
    schema = ScoreOutput.model_json_schema()
    out = _inline_refs(schema, schema.get("$defs", {}))
    out.pop("title", None)
    out["properties"]["items"]["items"]["properties"]["item_id"] = {"type": "string", "enum": item_ids}
    return out
