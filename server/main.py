import logging
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel

from server import evaluate, extract, llm, runs

logging.basicConfig(level=logging.INFO)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Startup Evaluator PoC")


@app.get("/api/health")
def health():
    return {"ok": True, "model": llm.get_model(), "mock": llm.is_mock()}


@app.post("/api/runs")
async def create_run(file: UploadFile = File(...), company_name: str = Form(""),
                     website_url: str = Form("")):
    # 30MB + 1바이트까지만 읽어 초과 여부를 판단한다
    data = await file.read(runs.MAX_BYTES + 1)
    try:
        meta = runs.create_run(data, file.filename or "deck.pdf", company_name, website_url)
    except runs.UploadError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"run_id": meta["run_id"], "page_count": meta["page_count"]}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    try:
        return runs.read_meta(run_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="해당 run을 찾을 수 없습니다.")


@app.post("/api/runs/{run_id}/extract")
def run_extract(run_id: str):
    try:
        meta = runs.read_meta(run_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="해당 run을 찾을 수 없습니다.")
    runs.write_meta(run_id, {**meta, "status": "extracting", "error": None})
    try:
        result = extract.extract_run(run_id)
    except Exception as e:  # 사용자에게 원인을 보여주고 상태를 실패로 남긴다
        logging.getLogger("extract").exception("추출 실패 run=%s", run_id)
        runs.write_meta(run_id, {**meta, "status": "extract_failed", "error": str(e)[:500]})
        raise HTTPException(status_code=502, detail=f"추출에 실패했습니다: {str(e)[:300]}")
    runs.write_meta(run_id, {**meta, "status": "extracted", "error": None, "extract_usage": result["usage"]})
    return result


@app.get("/api/runs/{run_id}/extraction")
def get_extraction(run_id: str):
    try:
        path = runs.run_dir(run_id) / "extraction.json"
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="해당 run을 찾을 수 없습니다.")
    if not path.exists():
        raise HTTPException(status_code=404, detail="아직 추출 결과가 없습니다.")
    return FileResponse(path, media_type="application/json")


class EvaluateRequest(BaseModel):
    rubric_id: str
    weights_override: dict | None = None


@app.get("/api/rubrics")
def get_rubrics():
    return evaluate.list_rubrics()


@app.post("/api/runs/{run_id}/evaluate")
def run_evaluate(run_id: str, req: EvaluateRequest):
    try:
        meta = runs.read_meta(run_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="해당 run을 찾을 수 없습니다.")
    try:
        evaluate.load_rubric(req.rubric_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="알 수 없는 평가표입니다.")
    if not (runs.run_dir(run_id) / "extraction.json").exists():
        raise HTTPException(status_code=400, detail="먼저 정보 추출을 실행하세요.")

    def progress(stage, done, total):
        runs.write_meta(run_id, {**meta, "status": "evaluating", "progress": {"stage": stage, "done": done, "total": total}})

    progress("scoring", 0, 1)
    try:
        result = evaluate.evaluate_run(run_id, req.rubric_id, req.weights_override, progress)
    except Exception as e:
        logging.getLogger("evaluate").exception("평가 실패 run=%s", run_id)
        runs.write_meta(run_id, {**meta, "status": "evaluate_failed", "error": str(e)[:500]})
        raise HTTPException(status_code=502, detail=f"평가에 실패했습니다: {str(e)[:300]}")
    runs.write_meta(run_id, {**meta, "status": "evaluated", "progress": None, "error": None,
                             "rubric_id": req.rubric_id, "overall_score": result["overall"]["score"],
                             "eval_usage": result["usage"]})
    return result


@app.get("/api/runs/{run_id}/evaluation")
def get_evaluation(run_id: str, rubric_id: str | None = None):
    try:
        d = runs.run_dir(run_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="해당 run을 찾을 수 없습니다.")
    path = d / (f"evaluation_{rubric_id}.json" if rubric_id and rubric_id.isalnum() else "evaluation.json")
    if not path.exists():
        raise HTTPException(status_code=404, detail="아직 평가 결과가 없습니다.")
    return FileResponse(path, media_type="application/json")


@app.get("/api/runs/{run_id}/deck.pdf")
def get_deck(run_id: str):
    try:
        path = runs.run_dir(run_id) / "deck.pdf"
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="해당 run을 찾을 수 없습니다.")
    if not path.exists():
        raise HTTPException(status_code=404, detail="덱 파일이 없습니다.")
    return FileResponse(path, media_type="application/pdf")


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/report/{run_id}")
def report(run_id: str):
    return FileResponse(WEB_DIR / "report.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
