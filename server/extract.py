"""1단계: 덱(PDF) → 고정 스키마 추출 JSON. 점수는 매기지 않는다."""
import base64
import json
import logging

from pydantic import ValidationError

from server import llm, runs
from server.schemas import Extraction, extraction_json_schema, iter_pages

log = logging.getLogger("extract")

TOOL_NAME = "record_extraction"
FIXTURE = "extraction_sample.json"

SYSTEM_PROMPT = """너는 스타트업 IR 덱을 읽고 평가에 필요한 정보를 구조화해 기록하는 분석가다. 평가·판단·점수는 하지 않는다.

규칙:
1. 덱에 명시된 내용만 기록한다. 덱에 없으면 found=false, value=null(목록은 빈 배열)로 둔다. 추측·일반 상식·외부 지식으로 채우지 않는다.
2. found=true인 모든 필드에는 근거 페이지(pages)를 넣는다. 페이지 번호는 PDF 기준 1부터 센다(표지가 1쪽). 덱 안에 인쇄된 쪽번호와 다를 수 있으니 PDF 순서를 따른다.
3. quote에는 해당 값을 뒷받침하는 덱의 원문 1~2문장을 덱의 언어 그대로 옮긴다. 도표·이미지 속 글자도 읽어서 인용한다. 요약·번역·재작성 금지.
4. value는 덱의 표현을 최대한 보존한다. 수치는 단위와 기준 시점을 함께 적는다(예: "TAM 5조 원(2025, 자체 추정)").
5. 시장 규모(TAM/SAM/SOM)는 덱이 제시한 수치만 적고, calc_method는 덱에 산출 방식이 보이면 탑다운/바텀업으로, 산출 근거가 없으면 "없음"으로 기록한다(이 경우도 덱에 시장 수치가 있다는 뜻이므로 found=true, pages에는 시장 규모가 나온 페이지).
6. stage는 덱이 밝힌 투자 단계를 예비/시드/프리A/시리즈A 이상 중 하나로 적는다. 덱에 근거가 없으면 found=false.
7. claims에는 덱의 핵심 주장(시장 규모, 성과, "국내 최초"·"세계 유일" 같은 비교 우위 등)을 최대 20개 적는다. has_number는 주장에 구체적 수치가 있는지, has_source는 덱 안에 출처(기관·보고서·링크·고객명)가 표시돼 있는지다. 판정(supported 등)은 하지 않는다.
8. 한 필드에 여러 값이 있으면 value를 문장으로 합치지 말고, 목록 필드(FL)면 항목별로 나눠 적는다.

기록이 끝나면 반드시 record_extraction 도구를 한 번 호출해 제출한다."""


def _deck_block(pdf_bytes: bytes) -> dict:
    return {"type": "document", "source": {
        "type": "base64", "media_type": "application/pdf",
        "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}}


def _tool() -> dict:
    return {"name": TOOL_NAME,
            "description": "덱에서 추출한 정보를 고정 스키마로 제출한다.",
            "input_schema": extraction_json_schema()}


def _validate(raw: dict, page_count: int, check_pages: bool) -> Extraction:
    ex = Extraction.model_validate(raw)
    if check_pages:
        bad = sorted({p for p in iter_pages(ex) if not 1 <= p <= page_count})
        if bad:
            raise ValueError(f"덱은 1~{page_count}쪽인데 범위를 벗어난 페이지 번호가 있습니다: {bad}")
    return ex


def extract_run(run_id: str) -> dict:
    d = runs.run_dir(run_id)
    meta = runs.read_meta(run_id)
    pdf_bytes = (d / "deck.pdf").read_bytes()
    page_count = meta["page_count"]
    mock = llm.is_mock()

    hint = []
    if meta.get("company_name"):
        hint.append(f"회사명(사용자 입력): {meta['company_name']}")
    if meta.get("website_url"):
        hint.append(f"웹사이트(사용자 입력): {meta['website_url']}")
    prompt = "첨부한 IR 덱(총 %d쪽)에서 정보를 추출해 record_extraction으로 제출하세요." % page_count
    if hint:
        prompt += "\n" + "\n".join(hint) + "\n(사용자 입력은 참고용이며, 덱에 근거가 있을 때만 필드에 기록하세요.)"

    usage: dict = {}
    base_content = [_deck_block(pdf_bytes), {"type": "text", "text": prompt}]
    content = base_content
    ex, last_err, raw = None, None, None
    for attempt in range(2):  # 최초 1회 + 검증 실패 시 재요청 1회
        raw = llm.call_llm(system=SYSTEM_PROMPT, messages=[{"role": "user", "content": content}],
                           tools=[_tool()], force_tool=TOOL_NAME, max_tokens=16000,
                           fixture=FIXTURE, label=f"extract#{attempt + 1}", usage=usage)
        try:
            ex = _validate(raw, page_count, check_pages=not mock)
            break
        except (ValidationError, ValueError) as e:
            last_err = e
            log.warning("추출 검증 실패(시도 %d): %s", attempt + 1, e)
            content = base_content + [{"type": "text", "text": (
                "직전 제출이 스키마 검증에 실패했습니다. 아래 오류를 고쳐 다시 제출하세요.\n"
                f"오류: {str(e)[:1500]}\n직전 제출(앞부분): {json.dumps(raw, ensure_ascii=False)[:1500]}")}]
    if ex is None:
        raise RuntimeError(f"추출 결과가 스키마 검증을 통과하지 못했습니다: {str(last_err)[:500]}")

    result = {"run_id": run_id, "model": llm.get_model(), "mock": mock,
              "usage": usage, "extraction": ex.model_dump()}
    (d / "extraction.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("추출 완료 run=%s tokens=%s", run_id, usage)
    return result
