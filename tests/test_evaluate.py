import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from server import evaluate, runs
from server.main import app
from server.schemas import ScoreOutput
from tests.test_runs import make_pdf

FX = runs.ROOT / "tests" / "fixtures"


def fixture(k=1) -> dict:
    return json.loads((FX / f"scores_sample_{k}.json").read_text(encoding="utf-8"))


def mini_rubric():
    return {"id": "mini", "name": "mini", "sections": [
        {"id": "s", "name": "S", "weight": 1.0, "items": [
            {"id": "a", "name": "A", "category": "business", "weight": 60, "question": "", "anchors": {}, "uses_fields": []},
            {"id": "b", "name": "B", "category": "technology", "weight": 40, "question": "", "anchors": {}, "uses_fields": []}]}]}


def mini_out(a, b, conf="medium"):
    def item(iid, s):
        if s is None:
            return {"item_id": iid, "score": None, "status": "insufficient_info", "rationale": "r", "evidence": [],
                    "confidence": "low", "follow_up_questions": ["q"]}
        return {"item_id": iid, "score": s, "status": "scored", "rationale": "r",
                "evidence": [{"page": 1, "quote": "q"}], "confidence": conf, "follow_up_questions": []}
    base = fixture()
    return ScoreOutput.model_validate({**base, "items": [item("a", a), item("b", b)]})


# ---- 평가표 구조 ----
@pytest.mark.parametrize("r", evaluate.list_rubrics(), ids=lambda r: r["id"])
def test_rubric_weights(r):
    assert abs(sum(s["weight"] for s in r["sections"]) - 1.0) < 1e-9
    for s in r["sections"]:
        assert sum(i["weight"] for i in s["items"]) == 100
        for i in s["items"]:
            assert set(i["anchors"]) == {"1", "3", "5"}


def test_three_presets_exist():
    assert {r["id"] for r in evaluate.list_rubrics()} == {"vc", "psst", "tech"}
    assert next(r for r in evaluate.list_rubrics() if r["id"] == "tech")["sections"][1]["weight"] == 0.7


# ---- 근거 없는 점수 0건 ----
def test_score_without_evidence_is_demoted():
    d = fixture()
    d["items"][0]["evidence"] = []          # score 있음 + evidence 없음
    d["items"][1]["evidence"] = [{"page": 2, "quote": "   "}]  # 공백 인용도 근거 아님
    out = ScoreOutput.model_validate(d)
    assert evaluate.demote_unsupported(out) == 2
    assert out.items[0].status == "insufficient_info" and out.items[0].score is None
    assert out.items[1].score is None
    assert all(i.evidence for i in out.items if i.status == "scored")


def test_scored_requires_score():
    d = fixture()
    d["items"][0].update(score=None, status="scored")
    with pytest.raises(ValidationError):
        ScoreOutput.model_validate(d)


def test_insufficient_forces_null_score():
    d = fixture()
    d["items"][0].update(score=4, status="insufficient_info")
    assert ScoreOutput.model_validate(d).items[0].score is None


def test_item_ids_must_match_rubric():
    ids = [i["id"] for i in evaluate.rubric_items(evaluate.load_rubric("vc"))]
    evaluate.validate_run(fixture(), ids, 3, check_pages=True)
    d = fixture()
    d["items"] = d["items"][:-1]
    with pytest.raises(ValueError, match="누락"):
        evaluate.validate_run(d, ids, 3, check_pages=True)
    d = fixture()
    d["items"][0]["evidence"][0]["page"] = 9
    with pytest.raises(ValueError, match="범위"):
        evaluate.validate_run(d, ids, 3, check_pages=True)


# ---- 집계 (손계산) ----
def test_item_mean_std_unstable():
    item = {**evaluate.rubric_items(evaluate.load_rubric("vc"))[0]}
    per_run = [{"status": "scored", "score": s, "confidence": c, "rationale": f"r{s}", "evidence": [{"page": 1, "quote": "q"}],
                "follow_up_questions": []} for s, c in ((2, "low"), (4, "medium"), (5, "medium"))]
    r = evaluate.aggregate_item(item, per_run)
    assert r["score_mean"] == 3.67           # (2+4+5)/3
    assert r["score_std"] == 1.25            # 모표준편차 sqrt(1.5556)
    assert r["unstable"] is True             # 1.25 >= 1.0
    assert r["confidence"] == "medium"       # 최빈값
    assert r["rationale"] == "r4"            # 평균 3.67에 가장 가까운 회차(4)


def test_item_stable_when_std_below_one():
    item = {**evaluate.rubric_items(evaluate.load_rubric("vc"))[0]}
    per_run = [{"status": "scored", "score": s, "confidence": "high", "rationale": "", "evidence": [], "follow_up_questions": []}
               for s in (3, 3, 4)]
    r = evaluate.aggregate_item(item, per_run)
    assert r["score_mean"] == 3.33 and r["score_std"] == 0.47 and r["unstable"] is False


def test_item_insufficient_when_most_runs_insufficient():
    item = {**evaluate.rubric_items(evaluate.load_rubric("vc"))[0]}
    mk = lambda s: {"status": "scored" if s else "insufficient_info", "score": s, "confidence": "low",
                    "rationale": "", "evidence": [], "follow_up_questions": []}
    assert evaluate.aggregate_item(item, [mk(3), mk(None), mk(None)])["status"] == "insufficient_info"
    assert evaluate.aggregate_item(item, [mk(3), mk(3), mk(None)])["status"] == "scored"


def test_section_score_and_coverage():
    # a(60)=5, b(40)=3 → (5*60+3*40)/100*20 = 84, 커버리지 100%
    agg = evaluate.aggregate(mini_rubric(), [mini_out(5, 3)] * 3)
    assert agg["sections"][0]["score"] == 84.0 and agg["sections"][0]["coverage"] == 100.0
    # b가 정보 부족 → 분모에서 제외: 5*60/60*20 = 100, 커버리지 60%
    agg = evaluate.aggregate(mini_rubric(), [mini_out(5, None)] * 3)
    assert agg["sections"][0]["score"] == 100.0 and agg["sections"][0]["coverage"] == 60.0
    assert agg["categories"]["technology"]["score"] is None


def test_weights_override():
    rub = mini_rubric()
    agg = evaluate.aggregate(rub, [mini_out(5, 3)] * 3, {"items": {"a": 20, "b": 80}})
    assert agg["sections"][0]["score"] == 68.0  # (5*20+3*80)/100*20


# ---- 엔드투엔드 (MOCK) ----
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "RUNS_DIR", tmp_path)
    monkeypatch.setenv("MOCK_LLM", "1")
    return TestClient(app)


def make_extracted_run(c):
    rid = c.post("/api/runs", files={"file": ("d.pdf", make_pdf(3), "application/pdf")}).json()["run_id"]
    assert c.post(f"/api/runs/{rid}/extract").status_code == 200
    return rid


def test_evaluate_requires_extraction(client):
    rid = client.post("/api/runs", files={"file": ("d.pdf", make_pdf(3), "application/pdf")}).json()["run_id"]
    r = client.post(f"/api/runs/{rid}/evaluate", json={"rubric_id": "vc"})
    assert r.status_code == 400


def test_unknown_rubric(client):
    rid = make_extracted_run(client)
    assert client.post(f"/api/runs/{rid}/evaluate", json={"rubric_id": "nope"}).status_code == 404


@pytest.mark.parametrize("rubric_id", ["vc", "psst", "tech"])
def test_evaluate_all_presets_mock(client, tmp_path, rubric_id):
    rid = make_extracted_run(client)
    r = client.post(f"/api/runs/{rid}/evaluate", json={"rubric_id": rubric_id})
    assert r.status_code == 200, r.text
    ev = r.json()
    assert (tmp_path / rid / "evaluation.json").exists()
    assert len(ev["items"]) == 13 and ev["n_runs"] == 3
    # 근거 없는 점수 0건
    assert all(i["evidence"] for i in ev["items"] if i["status"] == "scored")
    assert all(i["score_mean"] is None for i in ev["items"] if i["status"] == "insufficient_info")
    assert "market" in ev["unstable_items"]
    assert next(i for i in ev["items"] if i["item_id"] == "ip")["status"] == "insufficient_info"
    assert 0 < ev["overall"]["score"] <= 100 and ev["overall"]["coverage"] < 100
    assert len(ev["strengths"]) == 3 and len(ev["risks"]) == 3 and 5 <= len(ev["interview_questions"]) <= 10
    assert client.get(f"/api/runs/{rid}").json()["status"] == "evaluated"


def test_vc_scores_match_hand_calc(client):
    rid = make_extracted_run(client)
    ev = client.post(f"/api/runs/{rid}/evaluate", json={"rubric_id": "vc"}).json()
    sec = {s["id"]: s for s in ev["sections"]}
    assert sec["business"]["score"] == 62.0 and sec["business"]["coverage"] == 100.0
    assert sec["technology"]["score"] == 60.4 and sec["technology"]["coverage"] == 85.0
    assert ev["overall"]["score"] == 61.2
    # 섹션 가중치 override: 사업성 0 → 기술성 점수와 같아진다
    ev2 = client.post(f"/api/runs/{rid}/evaluate", json={
        "rubric_id": "vc", "weights_override": {"sections": {"business": 0, "technology": 1}}}).json()
    assert ev2["overall"]["score"] == 60.4


def test_rubrics_endpoint(client):
    assert {r["id"] for r in client.get("/api/rubrics").json()} == {"vc", "psst", "tech"}
