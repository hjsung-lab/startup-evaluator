"""run 폴더 관리: 업로드 저장, meta.json 읽기/쓰기."""
import hashlib
import io
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

ROOT = Path(__file__).resolve().parent.parent
# Vercel은 /tmp만 쓸 수 있다(인스턴스 간 공유 안 됨, 데모용). 로컬은 data/runs.
_default_runs = Path("/tmp/runs") if os.getenv("VERCEL") else ROOT / "data" / "runs"
RUNS_DIR = Path(os.getenv("RUNS_DIR", _default_runs))

MAX_BYTES = 30 * 1024 * 1024
MAX_PAGES = 100
RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


class UploadError(ValueError):
    """사용자에게 그대로 보여줄 한국어 메시지를 담는다."""


def new_run_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{hashlib.sha1(os.urandom(8)).hexdigest()[:6]}"


def run_dir(run_id: str) -> Path:
    if not RUN_ID_RE.match(run_id):
        raise FileNotFoundError(run_id)
    return RUNS_DIR / run_id


def validate_pdf(data: bytes) -> int:
    """PDF 검증 후 페이지 수를 반환한다."""
    if len(data) > MAX_BYTES:
        raise UploadError("파일 용량이 30MB를 넘습니다.")
    if not data.startswith(b"%PDF"):
        raise UploadError("PDF 파일만 업로드할 수 있습니다.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UploadError("암호가 걸린 PDF는 처리할 수 없습니다.")
        pages = len(reader.pages)
    except UploadError:
        raise
    except (PyPdfError, Exception):
        raise UploadError("PDF를 읽을 수 없습니다. 손상된 파일일 수 있습니다.")
    if pages < 1:
        raise UploadError("페이지가 없는 PDF입니다.")
    if pages > MAX_PAGES:
        raise UploadError(f"페이지 수가 100쪽을 넘습니다. (현재 {pages}쪽)")
    return pages


def create_run(data: bytes, filename: str, company_name: str, website_url: str) -> dict:
    pages = validate_pdf(data)
    run_id = new_run_id()
    d = run_dir(run_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "deck.pdf").write_bytes(data)
    meta = {
        "run_id": run_id,
        "company_name": company_name.strip(),
        "website_url": website_url.strip(),
        "filename": filename,
        "page_count": pages,
        "status": "uploaded",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    write_meta(run_id, meta)
    return meta


def write_meta(run_id: str, meta: dict) -> None:
    (run_dir(run_id) / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def read_meta(run_id: str) -> dict:
    return json.loads((run_dir(run_id) / "meta.json").read_text(encoding="utf-8"))
