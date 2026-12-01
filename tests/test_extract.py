import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from server import extract, runs
from server.main import app
from server.schemas import F, FL, Extraction, extraction_json_schema, iter_pages
from tests.test_runs import make_pdf


def sample():
    return json.loads((runs.ROOT / "tests" / "fixtures" / "extraction_sample.json").read_text(encoding="utf-8"))


def test_fixture_validates_and_pages_in_range():
    ex = Extraction.model_validate(sample())
    assert max(iter_pages(ex)) <= 3


def test_not_found_is_normalized():
    f = F(value="추측값", pages=[2], quote="q", found=False)
    assert f.value is None and f.pages == [] and f.quote is None
    fl = FL(value=["a"], pages=[1], quote="q", found=False)
    assert fl.value == [] and fl.pages == []


def test_found_requires_pages_and_value():
    with pytest.raises(ValidationError):
        F(value="x", pages=[], quote=None, found=True)
    with pytest.raises(ValidationError):
        FL(value=[], pages=[1], quote=None, found=True)


def test_page_range_check():
    d = sample()
    d["company"]["name"]["pages"] = [99]
    with pytest.raises(ValueError, match="범위"):
        extract._validate(d, 3, check_pages=True)


def test_json_schema_is_inlined():
    s = json.dumps(extraction_json_schema())
    assert "$ref" not in s and "$defs" not in s


def test_extract_endpoint_mock(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "RUNS_DIR", tmp_path)
    monkeypatch.setenv("MOCK_LLM", "1")
    c = TestClient(app)
    rid = c.post("/api/runs", files={"file": ("d.pdf", make_pdf(3), "application/pdf")}).json()["run_id"]
    r = c.post(f"/api/runs/{rid}/extract")
    assert r.status_code == 200
    assert (tmp_path / rid / "extraction.json").exists()
    assert c.get(f"/api/runs/{rid}").json()["status"] == "extracted"
    assert c.get(f"/api/runs/{rid}/extraction").json()["extraction"]["company"]["name"]["found"] is True
