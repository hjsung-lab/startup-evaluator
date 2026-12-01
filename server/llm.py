"""Anthropic 호출 래퍼: 재시도(지수 백오프), 타임아웃, 토큰 로깅, MOCK 모드."""
import json
import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("llm")

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = ROOT / "tests" / "fixtures"
DEFAULT_FIXTURE = "mock_response.json"

MAX_RETRIES = 3
TIMEOUT_SEC = 300.0


def is_mock() -> bool:
    return os.getenv("MOCK_LLM", "0") == "1"


def get_model() -> str:
    return os.getenv("EVAL_MODEL", "claude-sonnet-5-5")


def load_fixture(name: str = DEFAULT_FIXTURE) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


_client = None


def _get_client():
    global _client
    if _client is None:
        import anthropic

        key = os.getenv("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY가 설정되지 않았습니다. .env를 확인하세요.")
        _client = anthropic.Anthropic(api_key=key, timeout=TIMEOUT_SEC, max_retries=0)
    return _client


def call_llm(*, system, messages, tools=None, force_tool=None, max_tokens=16000,
             effort="medium", fixture=DEFAULT_FIXTURE, label="call", usage=None):
    """LLM을 호출한다. MOCK_LLM=1이면 fixture JSON(dict)을 반환한다.

    force_tool: 호출을 요구할 tool 이름. Sonnet 5.5는 tool_choice any/tool 강제가 400이므로
      tool_choice=auto + system 지시로 요청하고, tool_use가 없으면 재시도한다.
    usage: 주어지면 input_tokens/output_tokens/calls를 누적한다.
    반환: tool_use input(dict) 또는 텍스트(str).
    """
    if is_mock():
        log.info("[%s] MOCK 모드: fixture=%s", label, fixture)
        return load_fixture(fixture)

    import anthropic

    client = _get_client()
    if force_tool:
        system = (f"{system}\n\n반드시 `{force_tool}` 도구를 호출해 결과를 제출하세요. "
                  "도구 호출 없이 텍스트로 답하지 마세요.")
    kwargs = dict(model=get_model(), max_tokens=max_tokens, system=system, messages=messages,
                  output_config={"effort": effort})
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = {"type": "auto"}
    if os.getenv("LLM_FALLBACKS", "1") == "1":
        # 안전 분류기 거절 시 서버가 대체 모델로 재시도 (server-side fallback)
        kwargs["betas"] = ["server-side-fallback-2026-07-01"]
        kwargs["fallbacks"] = "default"

    last_err = None
    for attempt in range(MAX_RETRIES):
        started = time.time()
        try:
            resp = client.beta.messages.create(**kwargs)
            log.info("[%s] tokens in=%s out=%s stop=%s time=%.1fs", label,
                     resp.usage.input_tokens, resp.usage.output_tokens, resp.stop_reason,
                     time.time() - started)
            if usage is not None:
                usage["input_tokens"] = usage.get("input_tokens", 0) + resp.usage.input_tokens
                usage["output_tokens"] = usage.get("output_tokens", 0) + resp.usage.output_tokens
                usage["calls"] = usage.get("calls", 0) + 1
            if resp.stop_reason == "refusal":
                raise RuntimeError("모델이 요청을 거절했습니다(refusal).")
            for block in resp.content:
                if block.type == "tool_use" and (not force_tool or block.name == force_tool):
                    return block.input
            if force_tool:
                if resp.stop_reason == "max_tokens":
                    raise RuntimeError("출력이 max_tokens에서 잘렸습니다. 덱이 너무 길거나 응답이 큽니다.")
                raise _NoToolUse(f"{force_tool} 호출이 없었습니다(stop_reason={resp.stop_reason}).")
            return "".join(b.text for b in resp.content if b.type == "text")
        except (anthropic.APIConnectionError, anthropic.APITimeoutError,
                anthropic.RateLimitError, anthropic.InternalServerError, _NoToolUse) as e:
            last_err = e
            wait = 2 ** attempt
            log.warning("[%s] 시도 %d/%d 실패(%s), %ds 후 재시도", label, attempt + 1, MAX_RETRIES, e, wait)
            time.sleep(wait)
    raise RuntimeError(f"LLM 호출이 {MAX_RETRIES}회 모두 실패했습니다: {last_err}")


class _NoToolUse(Exception):
    pass
