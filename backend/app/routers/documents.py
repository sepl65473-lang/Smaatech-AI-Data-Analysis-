"""
Document Intelligence Router — Phase 4A

Isolated endpoints for OCR & document classification:
  POST /api/documents/analyze        — Upload PDF or image (PNG/JPG/JPEG/TIFF) for OCR + classification
  GET  /api/documents/{session_id}   — Retrieve stored document analysis session
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.config import settings
from app.routers.auth import current_user
from app.services.doc_classifier import classify_document
from app.services.ocr_engine import (
    SUPPORTED_DOCUMENT_EXTENSIONS,
    extract_document_text,
)
from app.session.store import session_store

router = APIRouter(tags=["documents"])
log = logging.getLogger(__name__)


def _check_session_access(data: dict, request: Request | None) -> None:
    owner_id = data.get("owner_id")
    if owner_id and request:
        user = current_user(request)
        if not user or (user.get("id") != owner_id and user.get("role") != "administrator"):
            raise HTTPException(
                status_code=403,
                detail="Access denied. You do not have permission to access this document session.",
            )


@router.post("/documents/analyze")
async def analyze_document(file: UploadFile = File(...), request: Request = None):
    """
    Extract text (digital PDF or scanned PDF/image OCR) and classify document type.
    """
    filename = file.filename or "document"
    _, ext_raw = os.path.splitext(filename.lower())
    ext = ext_raw.lstrip(".")

    if ext not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported document format '.{ext}'. "
                "Supported formats: PDF, PNG, JPG, JPEG, TIFF."
            ),
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    if len(file_bytes) > settings.MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds the {settings.MAX_UPLOAD_SIZE_MB} MB upload limit.",
        )

    try:
        ocr_result = await asyncio.to_thread(extract_document_text, file_bytes, filename)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("Document OCR extraction failed for %s", filename)
        raise HTTPException(status_code=500, detail=f"Document processing failed: {exc}") from exc

    classification = classify_document(ocr_result.get("full_text", ""), filename)

    session_id = session_store.create()
    user = current_user(request) if request else None
    owner_id = user.get("id") if user else None
    generated_at = datetime.now(timezone.utc).isoformat()

    payload = {
        "session_id": session_id,
        "analysis_type": "document",
        "filename": filename,
        "file_type": ocr_result["file_type"],
        "document_type": classification["document_type"],
        "display_label": classification["display_label"],
        "classification": classification,
        "page_count": ocr_result["page_count"],
        "is_scanned_document": ocr_result["is_scanned_document"],
        "ocr_used": ocr_result["ocr_used"],
        "ocr_confidence": ocr_result["overall_confidence"],
        "full_text": ocr_result["full_text"],
        "pages": ocr_result["pages"],
        "warnings": ocr_result["warnings"],
        "generated_at": generated_at,
    }
    if owner_id:
        payload["owner_id"] = owner_id

    session_store.set(session_id, payload)
    return {k: v for k, v in payload.items() if k != "owner_id"}


@router.get("/documents/{session_id}")
async def get_document_analysis(session_id: str, request: Request = None):
    """Retrieve a stored Phase 4A document analysis session."""
    data = session_store.get(session_id)
    if data is None or data.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Document session not found or expired.")
    _check_session_access(data, request)
    return {k: v for k, v in data.items() if k != "owner_id"}
