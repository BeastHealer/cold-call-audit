import logging
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import markdown
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from services import (
    Settings,
    analyze_transcript,
    get_audit_by_id,
    init_database_with_retry,
    list_recent_audits,
    load_audit_prompt,
    save_audit_result,
    transcribe_media,
)

ALLOWED_EXTENSIONS = {".mp3", ".ogg", ".opus", ".wav", ".flac"}
ALLOWED_MIME_PREFIXES = ("audio/",)
MAX_UPLOAD_BYTES = 500 * 1024 * 1024

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

settings: Settings | None = None
audit_prompt: str = ""


@asynccontextmanager
async def lifespan(_: FastAPI):
    global settings, audit_prompt

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    load_dotenv()
    settings = Settings.from_env()
    init_database_with_retry(settings.database_url)
    audit_prompt = load_audit_prompt(BASE_DIR / "prompt.md")
    logging.info("Web app ready. LLM provider: %s", settings.llm_provider)
    yield


app = FastAPI(title="Cold Call Audit", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _require_settings() -> Settings:
    if settings is None:
        raise HTTPException(status_code=503, detail="Application is not initialized.")
    return settings


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w.\-]", "_", name or "").strip("._")
    return cleaned or "upload.bin"


def _is_allowed_upload(filename: str, content_type: str | None) -> bool:
    extension = Path(filename).suffix.lower()
    if extension in ALLOWED_EXTENSIONS:
        return True
    if content_type and content_type.startswith(ALLOWED_MIME_PREFIXES):
        return True
    return False


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    current = _require_settings()
    recent = list_recent_audits(current.database_url)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "llm_provider": current.llm_provider,
            "recent": recent,
        },
    )


@app.get("/audits/{audit_id}", response_class=HTMLResponse)
async def audit_page(request: Request, audit_id: int):
    current = _require_settings()
    audit = get_audit_by_id(current.database_url, audit_id)
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")

    analysis_html = ""
    if audit.get("analysis"):
        analysis_html = markdown.markdown(audit["analysis"], extensions=["extra", "sane_lists"])

    return templates.TemplateResponse(
        request,
        "result.html",
        {
            "audit": audit,
            "analysis_html": analysis_html,
            "llm_provider": current.llm_provider,
        },
    )


@app.get("/api/audits/{audit_id}")
async def audit_api(audit_id: int):
    current = _require_settings()
    audit = get_audit_by_id(current.database_url, audit_id)
    if not audit:
        raise HTTPException(status_code=404, detail="Audit not found.")
    return audit


@app.post("/api/analyze")
async def analyze_upload(file: UploadFile = File(...)):
    current = _require_settings()
    original_name = file.filename or "upload.bin"
    safe_name = _safe_filename(original_name)

    if not _is_allowed_upload(safe_name, file.content_type):
        raise HTTPException(
            status_code=400,
            detail="Поддерживаются аудиофайлы SpeechKit: mp3, ogg, wav, flac.",
        )

    transcript: str | None = None
    analysis: str | None = None

    try:
        with tempfile.TemporaryDirectory(prefix="stt_audit_") as tmp_dir:
            local_path = Path(tmp_dir) / safe_name
            total_size = 0
            with local_path.open("wb") as output:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail="Файл слишком большой (лимит 500 МБ).")
                    output.write(chunk)

            if total_size == 0:
                raise HTTPException(status_code=400, detail="Пустой файл.")

            transcript = transcribe_media(local_path, current)
            analysis = analyze_transcript(transcript, audit_prompt, current)

        audit_id = save_audit_result(
            database_url=current.database_url,
            filename=safe_name,
            transcript=transcript,
            analysis=analysis,
            llm_provider=current.llm_provider,
            status="success",
            error_message=None,
        )
        return JSONResponse(
            {
                "id": audit_id,
                "filename": safe_name,
                "transcript": transcript,
                "analysis": analysis,
                "llm_provider": current.llm_provider,
                "status": "success",
                "redirect_url": f"/audits/{audit_id}",
            }
        )
    except HTTPException:
        raise
    except Exception as error:
        logging.exception("Failed to process upload: %s", error)
        try:
            save_audit_result(
                database_url=current.database_url,
                filename=safe_name,
                transcript=transcript,
                analysis=analysis,
                llm_provider=current.llm_provider,
                status="failed",
                error_message=str(error),
            )
        except Exception as db_error:
            logging.exception("Failed to save failed audit: %s", db_error)

        raise HTTPException(
            status_code=500,
            detail="Не удалось обработать файл. Проверьте ключи API и попробуйте снова.",
        ) from error
