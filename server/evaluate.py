"""2단계: 덱 PDF + 추출 JSON + 평가표 → 항목별 점수·근거·확신도, N회 채점 집계."""
import json
import logging
import math
import os
import statistics
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from server import llm, runs
from server.extract import _deck_block
from server.schemas import ScoreOutput, score_json_schema

log = logging.getLogger("evaluate")

RUBRIC_DIR = Path(__file__).resolve().parent / "rubrics"
TOOL_NAME = "record_scores"
UNSTABLE_STD = 1.0
CONF_ORDER = {"low": 0, "medium": 1, "high": 2}


# ---------------- 평가표 ----------------
def list_rubrics() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RUBRIC_DIR.glob("*.json"))]


def load_rubric(rubric_id: str) -> dict:
    p = RUBRIC_DIR / f"{rubric_id}.json"
    if not rubric_id.isalnum() or not p.exists():
        raise FileNotFoundError(rubric_id)
    return json.loads(p.read_text(encoding="utf-8"))


def rubric_items(rubric: dict) -> list[dict]:
    """항목 목록(섹션 정보 포함)."""
    out = []
    for s in rubric["sections"]:
        for it in s["items"]:
            out.append({**it, "section_id": s["id"], "section_name": s["name"], "section_weight": s["weight"]})
    return out


# ---------------- 프롬프트 ----------------
PRINCIPLES = """평가 원칙 (반드시 지킨다):
1. 근거 없는 점수 금지: 모든 점수에는 evidence(덱의 page 번호 + 원문 인용 1~2문장)가 있어야 한다. 근거를 댈 수 없으면 score는 null, status는 "insufficient_info"로 한다.
2. "정보 없음"은 "나쁨"이 아니다: 덱에 내용이 없다는 이유로 점수를 깎지 않는다. 정보 부족은 insufficient_info로 따로 표시하고 follow_up_questions에 확인할 질문을 적는다. 덱에 내용이 있으나 수준이 낮은 경우에만 낮은 점수를 준다.
3. 주장 분류: 덱의 핵심 주장(시장 규모, 성과, "국내 최초" 등)은 supported(덱 안에 수치·출처가 있음) / unsupported(근거 없음) / needs_external_check(외부 확인 필요)로 분류하고 이유를 적는다. 추출 JSON의 claims를 기준으로 판정하되 덱에서 확인되는 중요한 주장이 빠졌으면 추가한다.
4. 점수 일관성: 각 항목의 1·3·5점 기준(anchor)을 그대로 적용한다. 2점은 1점과 3점 사이, 4점은 3점과 5점 사이일 때만 쓴다. 기준에 못 미치면 낮게, 넘으면 높게 주되 기준 문구와 덱 내용을 비교해 판단한다."""


def build_system(rubric: dict) -> str:
    lines = [f"너는 스타트업 IR 덱을 '{rubric['name']}' 평가표로 채점하는 1차 심사 보조자다. 최종 투자·선정 결정은 하지 않고, 사람 심사자가 판단할 근거를 정리한다.",
             "", PRINCIPLES, "", "## 평가 항목과 점수 기준 (anchors)"]
    for it in rubric_items(rubric):
        a = it["anchors"]
        lines += [f"\n### {it['id']} — {it['name']} (구분: {'사업성' if it['category'] == 'business' else '기술성'})",
                  f"질문: {it['question']}",
                  f"- 1점: {a['1']}", f"- 3점: {a['3']}", f"- 5점: {a['5']}",
                  f"참고할 추출 필드: {', '.join(it['uses_fields'])}"]
    lines += ["", "## 출력 규칙",
              "- items에는 위 항목을 id별로 정확히 한 번씩, 모두 포함한다.",
              "- rationale은 한국어 2~3문장. evidence의 quote는 덱의 언어 그대로 1~2문장, page는 PDF 기준 1부터.",
              "- confidence: 근거가 명확하면 high, 일부 추정이 필요하면 medium, 근거가 빈약하면 low.",
              "- strengths 3개, risks 3개, interview_questions 5~10개는 한국어로 쓴다.",
              "- 평가가 끝나면 반드시 record_scores 도구를 한 번 호출해 제출한다."]
    return "\n".join(lines)


def build_user_content(pdf_bytes: bytes, extraction: dict, page_count: int) -> list[dict]:
    text = (f"첨부한 IR 덱(총 {page_count}쪽)을 평가표로 채점해 record_scores로 제출하세요.\n\n"
            "아래는 1단계에서 덱으로부터 추출한 정보입니다(검증 전 참고 자료이며, 점수의 근거는 원본 덱에서 직접 확인하세요).\n"
            "<extraction>\n" + json.dumps(extraction, ensure_ascii=False) + "\n</extraction>")
    return [_deck_block(pdf_bytes), {"type": "text", "text": text}]


# ---------------- 단일 회차 채점 + 검증 ----------------
def demote_unsupported(out: ScoreOutput) -> int:
    """점수가 있는데 evidence가 비었으면 insufficient_info로 강등한다. 강등 건수 반환."""
    n = 0
    for it in out.items:
        if it.status == "scored" and not [e for e in it.evidence if e.quote.strip()]:
            it.score, it.status = None, "insufficient_info"
            it.rationale = (it.rationale + " (근거 인용이 없어 점수를 부여하지 않고 정보 부족으로 처리했습니다.)").strip()
            it.confidence = "low"
            n += 1
    return n


def validate_run(raw: dict, item_ids: list[str], page_count: int, check_pages: bool) -> tuple[ScoreOutput, int]:
    out = ScoreOutput.model_validate(raw)
    got = [i.item_id for i in out.items]
    if sorted(got) != sorted(item_ids):
        missing = sorted(set(item_ids) - set(got))
        extra = sorted(set(got) - set(item_ids))
        dup = sorted({g for g in got if got.count(g) > 1})
        raise ValueError(f"항목 id가 평가표와 다릅니다. 누락={missing} 초과={extra} 중복={dup}")
    if check_pages:
        bad = sorted({e.page for i in out.items for e in i.evidence if not 1 <= e.page <= page_count}
                     | {c.page for c in out.claims if not 1 <= c.page <= page_count})
        if bad:
            raise ValueError(f"덱은 1~{page_count}쪽인데 범위를 벗어난 페이지 번호가 있습니다: {bad}")
    return out, demote_unsupported(out)


def score_once(k: int, rubric: dict, content: list[dict], page_count: int, usage: dict) -> tuple[ScoreOutput, int]:
    item_ids = [i["id"] for i in rubric_items(rubric)]
    mock = llm.is_mock()
    system = build_system(rubric)
    tool = {"name": TOOL_NAME, "description": "평가표 채점 결과를 제출한다.",
            "input_schema": score_json_schema(item_ids)}
    fixture = f"scores_sample_{(k % 3) + 1}.json"
    cur, last_err, raw = content, None, None
    for attempt in range(2):
        raw = llm.call_llm(system=system, messages=[{"role": "user", "content": cur}], tools=[tool],
                           force_tool=TOOL_NAME, max_tokens=16000, effort="high", fixture=fixture,
                           label=f"score#{k + 1}.{attempt + 1}", usage=usage)
        try:
            return validate_run(raw, item_ids, page_count, check_pages=not mock)
        except (ValidationError, ValueError) as e:
            last_err = e
            log.warning("채점 검증 실패(회차 %d, 시도 %d): %s", k + 1, attempt + 1, e)
            cur = content + [{"type": "text", "text": (
                "직전 제출이 검증에 실패했습니다. 아래 오류를 고쳐 다시 제출하세요.\n"
                f"오류: {str(e)[:1500]}\n직전 제출(앞부분): {json.dumps(raw, ensure_ascii=False)[:1500]}")}]
    raise RuntimeError(f"채점 결과가 검증을 통과하지 못했습니다(회차 {k + 1}): {str(last_err)[:400]}")


# ---------------- 집계 ----------------
def _mode_confidence(values: list[str]) -> str:
    counts: dict[str, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    best = max(counts.values())
    return min((v for v, c in counts.items() if c == best), key=lambda v: CONF_ORDER[v])


def aggregate_item(item: dict, per_run: list[dict]) -> dict:
    """한 항목의 N회 채점을 평균·표준편차·최빈 confidence로 합친다.
    scored 회차가 절반을 넘지 않으면 insufficient_info."""
    n = len(per_run)
    scored = [r for r in per_run if r["status"] == "scored"]
    base = {"item_id": item["id"], "name": item["name"], "category": item["category"],
            "section_id": item["section_id"], "weight": item["weight"],
            "scores": [r["score"] for r in per_run]}
    if len(scored) * 2 <= n:
        rep = next((r for r in per_run if r["status"] != "scored"), per_run[0])
        return {**base, "status": "insufficient_info", "score_mean": None, "score_std": None, "unstable": False,
                "confidence": _mode_confidence([r["confidence"] for r in per_run]),
                "rationale": rep["rationale"], "evidence": rep["evidence"],
                "follow_up_questions": rep["follow_up_questions"]}
    vals = [r["score"] for r in scored]
    mean = sum(vals) / len(vals)
    std = statistics.pstdev(vals) if len(vals) > 1 else 0.0
    rep = min(scored, key=lambda r: abs(r["score"] - mean))
    return {**base, "status": "scored", "score_mean": round(mean, 2), "score_std": round(std, 2),
            "unstable": std >= UNSTABLE_STD,
            "confidence": _mode_confidence([r["confidence"] for r in scored]),
            "rationale": rep["rationale"], "evidence": rep["evidence"],
            "follow_up_questions": rep["follow_up_questions"]}


def _weighted(items: list[dict], weight_of) -> tuple[float | None, float]:
    """(100점 환산 점수 | None, 정보 커버리지 %). insufficient 항목은 분모에서 뺀다."""
    total = sum(weight_of(i) for i in items)
    scored = [i for i in items if i["status"] == "scored"]
    sw = sum(weight_of(i) for i in scored)
    if not scored or sw <= 0:
        return None, 0.0
    score = sum(i["score_mean"] * weight_of(i) for i in scored) / sw * 20
    return round(score, 1), round(sw / total * 100, 1)


def apply_weights(rubric: dict, override: dict | None) -> list[dict]:
    """override: {"sections": {id: weight}, "items": {id: weight}}. 항목 dict에 유효 가중치를 계산해 넣는다."""
    override = override or {}
    sec_w = {s["id"]: float(override.get("sections", {}).get(s["id"], s["weight"])) for s in rubric["sections"]}
    item_w = override.get("items", {})
    items = []
    for it in rubric_items(rubric):
        items.append({**it, "weight": float(item_w.get(it["id"], it["weight"])), "section_weight": sec_w[it["section_id"]]})
    sec_total = {sid: sum(i["weight"] for i in items if i["section_id"] == sid) for sid in sec_w}
    for i in items:  # 유효 가중치: 섹션 가중치 x 섹션 내 비중
        i["effective"] = i["section_weight"] * i["weight"] / sec_total[i["section_id"]] if sec_total[i["section_id"]] else 0
    return items


def aggregate(rubric: dict, runs_out: list[ScoreOutput], override: dict | None = None) -> dict:
    items_w = apply_weights(rubric, override)
    by_id = {i["id"]: i for i in items_w}
    per_item_runs = {iid: [] for iid in by_id}
    for out in runs_out:
        for it in out.items:
            per_item_runs[it.item_id].append(it.model_dump())
    items = [aggregate_item(by_id[iid], per_item_runs[iid]) for iid in by_id]
    for it in items:
        it["effective_weight"] = round(by_id[it["item_id"]]["effective"], 4)

    sections = []
    for s in rubric["sections"]:
        sub = [i for i in items if i["section_id"] == s["id"]]
        score, cov = _weighted(sub, lambda i: i["weight"])
        sections.append({"id": s["id"], "name": s["name"], "weight": by_id[sub[0]["item_id"]]["section_weight"],
                         "score": score, "coverage": cov})
    categories = {}
    for cat, label in (("business", "사업성"), ("technology", "기술성")):
        sub = [i for i in items if i["category"] == cat]
        score, cov = _weighted(sub, lambda i: i["effective_weight"])
        categories[cat] = {"name": label, "score": score, "coverage": cov}
    live = [s for s in sections if s["score"] is not None]
    sw = sum(s["weight"] for s in live)
    overall_score = round(sum(s["score"] * s["weight"] for s in live) / sw, 1) if sw else None
    _, overall_cov = _weighted(items, lambda i: i["effective_weight"])

    # 항목 외 산출물(강점·리스크·주장·질문)은 평균에 가장 가까운 회차 것을 쓴다
    means = {i["item_id"]: i["score_mean"] for i in items if i["score_mean"] is not None}

    def dist(out: ScoreOutput) -> float:
        return sum(abs(it.score - means[it.item_id]) for it in out.items if it.score is not None and it.item_id in means)

    rep = min(runs_out, key=dist)
    return {"items": items, "sections": sections, "categories": categories,
            "overall": {"score": overall_score, "coverage": overall_cov},
            "unstable_items": [i["item_id"] for i in items if i["unstable"]],
            "strengths": rep.strengths, "risks": rep.risks,
            "claims": [c.model_dump() for c in rep.claims], "interview_questions": rep.interview_questions}


# ---------------- 실행 ----------------
def evaluate_run(run_id: str, rubric_id: str, weights_override: dict | None = None, progress=None) -> dict:
    d = runs.run_dir(run_id)
    meta = runs.read_meta(run_id)
    rubric = load_rubric(rubric_id)
    ext_path = d / "extraction.json"
    if not ext_path.exists():
        raise FileNotFoundError("extraction.json")
    extraction = json.loads(ext_path.read_text(encoding="utf-8"))["extraction"]
    content = build_user_content((d / "deck.pdf").read_bytes(), extraction, meta["page_count"])

    n_runs = max(1, int(os.getenv("EVAL_RUNS", "3")))
    usage: dict = {}
    outs: dict[int, ScoreOutput] = {}
    demoted = 0
    if progress:
        progress("scoring", 0, n_runs)
    with ThreadPoolExecutor(max_workers=n_runs) as pool:
        futs = {pool.submit(score_once, k, rubric, content, meta["page_count"], usage): k for k in range(n_runs)}
        for fut in as_completed(futs):
            out, dem = fut.result()  # 실패하면 예외 전파
            outs[futs[fut]] = out
            demoted += dem
            if progress:
                progress("scoring", len(outs), n_runs)
    if progress:
        progress("aggregating", n_runs, n_runs)
    ordered = [outs[k] for k in sorted(outs)]
    agg = aggregate(rubric, ordered, weights_override)

    result = {"run_id": run_id, "rubric_id": rubric["id"], "rubric_name": rubric["name"],
              "model": llm.get_model(), "mock": llm.is_mock(), "n_runs": n_runs,
              "evaluated_at": datetime.now().isoformat(timespec="seconds"),
              "weights_override": weights_override or None, "demoted_count": demoted,
              "usage": usage, **agg}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    (d / "evaluation.json").write_text(text, encoding="utf-8")
    (d / f"evaluation_{rubric['id']}.json").write_text(text, encoding="utf-8")
    # 중간 산출물: 회차별 원본 채점
    (d / f"evaluation_raw_{rubric['id']}.json").write_text(
        json.dumps([o.model_dump() for o in ordered], ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("평가 완료 run=%s rubric=%s overall=%s tokens=%s", run_id, rubric_id, agg["overall"], usage)
    return result
