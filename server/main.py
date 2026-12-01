import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from server import llm

logging.basicConfig(level=logging.INFO)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Startup Evaluator PoC")


@app.get("/api/health")
def health():
    return {"ok": True, "model": llm.get_model(), "mock": llm.is_mock()}


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/report/{run_id}")
def report(run_id: str):
    return FileResponse(WEB_DIR / "report.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
