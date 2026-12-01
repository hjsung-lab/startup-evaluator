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


def call_llm(*, system, messages, tools=None, tool_choice=None,
             max_tokens=8192, fixture=DEFAULT_FIXTURE, label="call"):
    """LLM을 호출한다. MOCK_LLM=1이면 fixture JSON(dict)을 반환하고,
    아니면 API 응답의 강제된 tool_use input(dict) 또는 텍스트(str)를 반환한다."""
    if is_mock():
        log.info("[%s] MOCK 모드: fixture=%s", label, fixture)
        return load_fixture(fixture)

    import anthropic

    client = _get_client()
    kwargs = dict(model=get_model(), max_tokens=max_tokens, system=system, messages=messages)
    if tools:
        kwargs["tools"] = tools
    if tool_choice:
        kwargs["tool_choice"] = tool_choice

    last_err = None
    for attempt in range(MAX_RETRIES):
        started = time.time()
        try:
            resp = client.messages.create(**kwargs)
            log.info("[%s] tokens in=%s out=%s time=%.1fs", label,
                     resp.usage.input_tokens, resp.usage.output_tokens, time.time() - started)
            for block in resp.content:
                if block.type == "tool_use":
                    return block.input
            return "".join(b.text for b in resp.content if b.type == "text")
        except (anthropic.APIConnectionError, anthropic.APITimeoutError,
                anthropic.RateLimitError, anthropic.InternalServerError) as e:
            last_err = e
            wait = 2 ** attempt
            log.warning("[%s] 시도 %d/%d 실패(%s), %ds 후 재시도", label, attempt + 1, MAX_RETRIES, e, wait)
            time.sleep(wait)
    raise RuntimeError(f"LLM 호출이 {MAX_RETRIES}회 모두 실패했습니다: {last_err}")
