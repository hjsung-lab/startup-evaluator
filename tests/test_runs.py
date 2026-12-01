import io

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from server import runs
from server.main import app


def make_pdf(pages=3) -> bytes:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=300, height=200)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "RUNS_DIR", tmp_path)
    return TestClient(app)


def upload(client, data, name="deck.pdf", **form):
    return client.post("/api/runs", files={"file": (name, data, "application/pdf")}, data=form)


def test_upload_and_fetch(client, tmp_path):
    pdf = make_pdf(3)
    r = upload(client, pdf, company_name="테스트사", website_url="https://a.com")
    assert r.status_code == 200
    body = r.json()
    assert body["page_count"] == 3
    rid = body["run_id"]
    assert (tmp_path / rid / "meta.json").exists()
    assert client.get(f"/api/runs/{rid}/deck.pdf").content == pdf
    assert client.get(f"/api/runs/{rid}").json()["company_name"] == "테스트사"


def test_rejects_non_pdf(client):
    r = upload(client, b"hello world", name="a.pdf")
    assert r.status_code == 400
    assert "PDF" in r.json()["detail"]


def test_rejects_too_large(client):
    r = upload(client, b"%PDF" + b"0" * (runs.MAX_BYTES + 10))
    assert r.status_code == 400
    assert "30MB" in r.json()["detail"]


def test_rejects_too_many_pages(client):
    r = upload(client, make_pdf(101))
    assert r.status_code == 400
    assert "100쪽" in r.json()["detail"]


def test_bad_run_id(client):
    assert client.get("/api/runs/..%2f..%2fetc/deck.pdf").status_code == 404
    assert client.get("/api/runs/20200101-000000-abcdef/deck.pdf").status_code == 404
