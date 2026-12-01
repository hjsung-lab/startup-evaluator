"""Vercel 진입점. 로컬 실행은 `uvicorn server.main:app --reload`를 그대로 쓴다."""
from server.main import app  # noqa: F401
