import time
import os
import io
import json
import shutil
import subprocess
import tempfile
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from backend.app.models.schemas import DocumentCheckResponse
from backend.app.services.pipeline import (
    check_document_pipeline,
    check_document_with_warnings,
    get_llm_status,
    get_regional_matcher,
    reload_pipeline,
)
from backend.app.services.docx_handler import (
    add_comments_to_docx,
    apply_text_replacements,
    extract_docx_text_and_comments,
    extract_odt_text,
    remove_comments_from_docx,
)
from backend.app.paths import data_path

app = FastAPI(title="ИИ-Помощник проверки правописания | ХМАО — Югра")
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class TextCheckRequest(BaseModel):
    text: str
    use_llm: bool = False


class AddReferenceRequest(BaseModel):
    category: str  # 'toponyms' | 'fios' | 'organizations' | 'words'
    value: str


class SedDeloCheckRequest(BaseModel):
    rcpd_id: str = ""
    doc_kind: str = "Исходящее письмо"
    correspondent: str = ""
    signer: str = ""
    subject: str = ""
    body: str = ""
    use_llm: bool = False


def _compute_stats(errors) -> dict:
    return {
        "total_errors": len(errors),
        "toponyms": sum(1 for e in errors if e.type == "reference_toponym"),
        "fio": sum(1 for e in errors if e.type == "reference_fio"),
        "org": sum(1 for e in errors if e.type == "reference_org"),
        "punctuation": sum(1 for e in errors if e.type == "punctuation"),
        "spelling": sum(1 for e in errors if e.type in ("spelling", "oov")),
        "grammar": sum(1 for e in errors if e.type == "grammar"),
    }


@app.get("/api/v1/health")
async def health():
    llm = get_llm_status()
    return {
        "status": "ok",
        "mode": "hybrid-cpu",
        "gigachat_configured": llm["configured"],
        "gigachat_model": llm["model"] if llm["configured"] else None,
    }


@app.get("/api/v1/references")
async def get_references():
    """Возвращает региональные справочники Югры (ХМАО — Югра, admhmao.ru + реестр) и пользовательский словарь сотрудников."""
    m = get_regional_matcher()
    toponyms = sorted(set(
        m.terms.get("cities", [])
        + m.terms.get("regions", [])
        + m.catalog.get("toponyms", [])
        + m.admhmao_data.get("toponyms", [])
        + m.custom_data.get("toponyms", [])
    ))
    all_toponyms_count = len(set(m.terms.get("settlements", []) + toponyms))
    fio_entries = []
    seen_fio_names = set()
    for f in list(m.admhmao_data.get("fios", [])) + list(m.catalog.get("fios", [])):
        if isinstance(f, dict) and f.get("name") and f["name"] not in seen_fio_names:
            seen_fio_names.add(f["name"])
            fio_entries.append({
                "name": f["name"],
                "post": f.get("post") or "",
                "department": f.get("department") or "",
            })
    for cf in m.custom_data.get("fios", []):
        if cf not in seen_fio_names:
            seen_fio_names.add(cf)
            fio_entries.append({"name": cf, "post": "Добавлено сотрудником", "department": ""})
    fios = [x["name"] for x in fio_entries]
    orgs = list(dict.fromkeys(
        [o["name"] for o in m.admhmao_data.get("organizations", []) if isinstance(o, dict) and "name" in o]
        + [o["name"] for o in m.catalog.get("organizations", []) if isinstance(o, dict) and "name" in o]
        + m.custom_data.get("organizations", [])
    ))
    words = m.custom_data.get("words", [])
    return {
        "counts": {
            "toponyms": all_toponyms_count,
            "fios": len(fios),
            "organizations": len(orgs),
            "custom_words": len(words),
        },
        "toponyms": toponyms,
        "fios": fios,
        "fio_details": fio_entries,
        "organizations": orgs,
        "custom": m.custom_data,
    }


@app.post("/api/v1/references")
async def add_reference(req: AddReferenceRequest):
    """Позволяет сотруднику добавить новое слово, ФИО, организацию или топоним в локальный словарь."""
    val = req.value.strip()
    if not val:
        raise HTTPException(status_code=400, detail="Пустое значение")
    if req.category not in ("toponyms", "fios", "organizations", "words"):
        raise HTTPException(status_code=400, detail="Неверная категория")

    custom_path = str(data_path("custom_dictionary.json"))
    data = {"toponyms": [], "fios": [], "organizations": [], "words": []}
    if os.path.exists(custom_path):
        try:
            with open(custom_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    for k in data:
                        data[k] = loaded.get(k, [])
        except Exception:
            pass

    if val not in data[req.category]:
        data[req.category].append(val)
        os.makedirs(os.path.dirname(custom_path), exist_ok=True)
        with open(custom_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        reload_pipeline()

    return {"status": "ok", "added": val, "category": req.category}


@app.post("/api/v1/check", response_model=DocumentCheckResponse)
async def check_text(req: TextCheckRequest):
    t0 = time.time()
    text = req.text
    if not text.strip():
        return DocumentCheckResponse(
            document_id="empty",
            filename="input.txt",
            processing_time_ms=0,
            stats={"total_errors": 0},
            errors=[]
        )

    errors, warnings = check_document_with_warnings(text, use_llm=req.use_llm)
    duration_ms = int((time.time() - t0) * 1000)

    return DocumentCheckResponse(
        document_id=f"doc-{int(time.time())}",
        filename="web-input.txt",
        processing_time_ms=duration_ms,
        stats=_compute_stats(errors),
        errors=errors,
        warnings=warnings,
    )


@app.post("/api/v1/integrations/sed-delo/check")
async def sed_delo_check(req: SedDeloCheckRequest):
    """REST-шлюз для СЭД «ДЕЛО» (ЭОС): проверяет поля РКПД и возвращает вердикт нормоконтроля для визы согласования."""
    t0 = time.time()
    parts = [p for p in (req.correspondent, req.subject, req.body, req.signer) if p and p.strip()]
    full_text = "\n\n".join(parts)
    if not full_text.strip():
        return {
            "rcpd_id": req.rcpd_id,
            "approved": True,
            "critical_count": 0,
            "warnings_count": 0,
            "processing_time_ms": 0.0,
            "summary_comment": "Замечаний не выявлено.",
            "errors": [],
        }

    errors, llm_warnings = check_document_with_warnings(full_text, use_llm=req.use_llm)
    duration_ms = round((time.time() - t0) * 1000, 1)
    critical = [e for e in errors if e.severity == "critical"]
    warnings = [e for e in errors if e.severity != "critical"]

    if not errors:
        summary = "Нормоконтроль Югры пройден: замечаний не выявлено."
    else:
        top_lines = [f"• [{e.rule}] «{e.error_text}» → «{e.suggested_text}»" for e in errors[:5]]
        summary = f"Выявлено замечаний: {len(errors)} (критичных: {len(critical)}).\n" + "\n".join(top_lines)

    return {
        "rcpd_id": req.rcpd_id,
        "doc_kind": req.doc_kind,
        "approved": len(critical) == 0,
        "critical_count": len(critical),
        "warnings_count": len(warnings),
        "processing_time_ms": duration_ms,
        "summary_comment": summary,
        "errors": [e.model_dump() for e in errors],
        "warnings": llm_warnings,
    }


@app.post("/api/v1/check-file-json")
async def check_file_json(file: UploadFile = File(...), use_llm: bool = False):
    """Принимает .docx/.txt и возвращает текст + ошибки в JSON для визуализации в Web UI."""
    t0 = time.time()
    contents = await file.read()
    filename = file.filename or "document.docx"

    if filename.endswith(".docx"):
        text, _ = extract_docx_text_and_comments(contents)
    elif filename.endswith(".odt"):
        text = extract_odt_text(contents)
    else:
        text = contents.decode("utf-8", errors="ignore")

    errors, warnings = check_document_with_warnings(text, use_llm=use_llm)
    duration_ms = int((time.time() - t0) * 1000)

    return {
        "filename": filename,
        "text": text,
        "processing_time_ms": duration_ms,
        "stats": _compute_stats(errors),
        "errors": [e.model_dump() for e in errors],
        "warnings": warnings,
    }


@app.post("/api/v1/check-file")
async def check_file(
    file: UploadFile = File(...),
    use_llm: bool = False,
    replacements: str = Form(""),
    include_comments: Optional[bool] = None,
    include_comments_form: Optional[str] = Form(None),
):
    """Принимает .docx, применяет принятые замены (если переданы) и возвращает .docx (чистый или со встроенными комментариями Word)."""
    t0 = time.time()
    contents = await file.read()
    filename = file.filename or "document.docx"

    # Определяем режим экспорта комментариев (поддерживает и Query, и FormData)
    should_include_comments = True
    if include_comments is not None:
        should_include_comments = bool(include_comments)
    elif include_comments_form is not None:
        should_include_comments = include_comments_form.strip().lower() in ("true", "1", "yes")

    if filename.endswith(".docx"):
        text, _ = extract_docx_text_and_comments(contents)
    elif filename.endswith(".odt"):
        text = extract_odt_text(contents)
    else:
        text = contents.decode("utf-8", errors="ignore")

    errors, warnings = check_document_with_warnings(text, use_llm=use_llm)
    duration_ms = int((time.time() - t0) * 1000)

    if filename.endswith(".docx"):
        accepted_replacements = []
        if replacements.strip():
            try:
                accepted_replacements = json.loads(replacements)
                if not isinstance(accepted_replacements, list):
                    accepted_replacements = []
            except json.JSONDecodeError:
                accepted_replacements = []

        corrected_docx = apply_text_replacements(contents, accepted_replacements, text)

        # Режим чистого экспорта (без комментариев Word)
        if not should_include_comments:
            clean_docx = remove_comments_from_docx(corrected_docx)
            return StreamingResponse(
                io.BytesIO(clean_docx),
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                headers={
                    "Content-Disposition": f"attachment; filename=clean_{filename}",
                    "X-Processing-Time-Ms": str(duration_ms),
                    "X-Errors-Count": str(len(errors)),
                    "X-GigaChat-Configured": "true" if get_llm_status()["configured"] else "false",
                }
            )

        # Режим рецензирования с комментариями Word
        if accepted_replacements:
            corrected_text, _ = extract_docx_text_and_comments(corrected_docx)
            errors, warnings = check_document_with_warnings(corrected_text, use_llm=use_llm)
            duration_ms = int((time.time() - t0) * 1000)
            annotated_docx = add_comments_to_docx(corrected_docx, errors, corrected_text)
        else:
            annotated_docx = add_comments_to_docx(corrected_docx, errors, text)

        return StreamingResponse(
            io.BytesIO(annotated_docx),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={
                "Content-Disposition": f"attachment; filename=annotated_{filename}",
                "X-Processing-Time-Ms": str(duration_ms),
                "X-Errors-Count": str(len(errors)),
                "X-GigaChat-Configured": "true" if get_llm_status()["configured"] else "false",
            }
        )

    return {
        "filename": filename,
        "processing_time_ms": duration_ms,
        "errors_count": len(errors),
        "errors": [e.model_dump() for e in errors],
        "warnings": warnings,
    }


@app.get("/api/v1/preview-capabilities")
async def preview_capabilities():
    """Проверяет доступность OpenOffice / LibreOffice (soffice) для точного PDF-рендеринга."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    return {"libreoffice_available": bool(soffice), "binary": soffice or None}


@app.post("/api/v1/preview-pdf")
async def preview_pdf(file: UploadFile = File(...)):
    """Конвертирует .docx/.doc/.odt в PDF через OpenOffice/LibreOffice API (soffice --headless) для 1-в-1 показа."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise HTTPException(
            status_code=501,
            detail="LibreOffice / OpenOffice (soffice) не установлен в текущем окружении. В Docker-контейнере он включён автоматически."
        )
    contents = await file.read()
    filename = os.path.basename(file.filename or "document.docx")
    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = os.path.join(tmpdir, filename)
        with open(in_path, "wb") as f:
            f.write(contents)
        try:
            proc = subprocess.run(
                [soffice, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", tmpdir, in_path],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=504, detail="Таймаут конвертации документа в PDF")
        if proc.returncode != 0:
            raise HTTPException(status_code=500, detail=f"Ошибка soffice: {proc.stderr.strip()}")
        stem = os.path.splitext(filename)[0]
        pdf_path = os.path.join(tmpdir, f"{stem}.pdf")
        if not os.path.exists(pdf_path):
            raise HTTPException(status_code=500, detail="PDF файл не создан после конвертации")
        with open(pdf_path, "rb") as pf:
            pdf_bytes = pf.read()
        return StreamingResponse(
            io.BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{stem}.pdf"'},
        )


static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

r7_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "r7-plugin"))
if os.path.exists(r7_dir):
    app.mount("/r7-plugin", StaticFiles(directory=r7_dir, html=True), name="r7-plugin")


@app.get("/")
async def serve_index():
    index_path = os.path.join(static_dir, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"message": "Web UI is ready."}


@app.get("/hmao-browser-extension.zip")
async def download_extension_zip():
    ext_path = os.path.join(static_dir, "hmao-browser-extension.zip")
    if os.path.exists(ext_path):
        return FileResponse(ext_path, media_type="application/zip", filename="hmao-browser-extension.zip")
    raise HTTPException(status_code=404, detail="Extension zip not found")
