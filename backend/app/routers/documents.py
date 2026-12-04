"""
Document Intelligence Router — Phase 4A + Phase 4B

Endpoints:
  POST  /api/documents/analyze                  — OCR, classification, Invoice/PO extraction & validation
  GET   /api/documents/{session_id}             — Retrieve document analysis session
  GET   /api/documents/{session_id}/original    — Stream original uploaded document bytes
  PATCH /api/documents/{session_id}/fields      — Manual correction with integer-version CAS & audit trail
  GET   /api/documents/{session_id}/export      — Export document as json | pdf | xlsx
  POST  /api/documents/match                    — Two-way Invoice vs PO matching (creates match_id)
  GET   /api/documents/matches/{match_id}       — Retrieve two-way match result
  GET   /api/documents/matches/{match_id}/export— Export match report as json | pdf | xlsx
"""

from __future__ import annotations

import asyncio
import base64
import copy
import gzip
import hashlib
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import ValidationError

from app.config import settings
from app.models.document import DocumentCorrectionRequest, DocumentLineItem, TwoWayMatchRequest
from app.routers.auth import current_user
from app.services.doc_classifier import classify_document
from app.services.doc_exporter import (
    build_document_json_bytes,
    build_document_pdf_bytes,
    build_document_xlsx_bytes,
)
from app.services.doc_extractors import extract_invoice, extract_purchase_order
from app.services.doc_extractors.common import fmt_dec, parse_date_field, to_decimal
from app.services.doc_matcher import match_invoice_and_po
from app.services.doc_validator import (
    append_audit_entry,
    validate_document_data,
    verify_audit_trail,
)
from app.services.ocr_engine import SUPPORTED_DOCUMENT_EXTENSIONS, extract_document_text
from app.session.store import SessionStore, VersionConflictError, session_store

router = APIRouter(tags=["documents"])
log = logging.getLogger(__name__)

_CHUNK_RAW_BYTES = 4 * 1024 * 1024  # 4 MB raw per chunk -> <= ~5.5 MB BSON
_MIME_BY_EXT = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "tiff": "image/tiff",
    "tif": "image/tiff",
}

_doc_registry = SessionStore(ttl_minutes=525600, collection_name="doc_registry")


def _check_session_access(data: dict, request: Request | None) -> tuple[dict | None, bool]:
    """
    Enforce owner or administrator access.
    Returns (user, cross_owner_admin_access).
    """
    user = current_user(request) if request else None
    owner_id = data.get("owner_id")
    if owner_id and request:
        if not user or (user.get("id") != owner_id and user.get("role") != "administrator"):
            raise HTTPException(
                status_code=403,
                detail="Access denied. You do not have permission to access this document session.",
            )
        if user.get("id") != owner_id and user.get("role") == "administrator":
            return user, True
    return user, False


def _save_raw_chunks(session_id: str, file_bytes: bytes, mime_type: str) -> dict[str, Any]:
    """Atomically stage compressed raw-file chunks with orphan cleanup on failure."""
    upload_id = uuid.uuid4().hex[:12]
    sha256 = hashlib.sha256(file_bytes).hexdigest()
    compressed = gzip.compress(file_bytes, compresslevel=6)
    chunk_keys: list[str] = []
    try:
        total_len = len(compressed)
        if total_len == 0:
            total_len = 1
        for idx, offset in enumerate(range(0, len(compressed), _CHUNK_RAW_BYTES)):
            chunk = compressed[offset: offset + _CHUNK_RAW_BYTES]
            key = f"{session_id}__raw_{upload_id}_{idx}"
            session_store.set(key, {"b64": base64.b64encode(chunk).decode("ascii"), "seq": idx})
            chunk_keys.append(key)
    except Exception:
        for k in chunk_keys:
            try:
                session_store.delete(k)
            except Exception:
                pass
        raise
    return {
        "upload_id": upload_id,
        "chunk_keys": chunk_keys,
        "sha256": sha256,
        "mime_type": mime_type,
        "raw_size": len(file_bytes),
    }


def _load_raw_bytes(raw_manifest: dict[str, Any]) -> bytes:
    chunk_keys = raw_manifest.get("chunk_keys") or []
    if not chunk_keys:
        raise HTTPException(status_code=404, detail="Original document file is no longer available.")
    parts: list[bytes] = []
    for k in chunk_keys:
        chunk_doc = session_store.get(k)
        if not chunk_doc or "b64" not in chunk_doc:
            raise HTTPException(status_code=404, detail="Original document chunk expired or missing.")
        # Refresh chunk TTL alongside parent access
        session_store.set(k, chunk_doc)
        parts.append(base64.b64decode(chunk_doc["b64"]))
    raw_bytes = gzip.decompress(b"".join(parts))
    if hashlib.sha256(raw_bytes).hexdigest() != raw_manifest.get("sha256"):
        raise HTTPException(status_code=500, detail="Original document integrity check failed.")
    return raw_bytes


def _refresh_raw_chunks_ttl(raw_manifest: dict[str, Any] | None) -> None:
    if not raw_manifest:
        return
    for k in raw_manifest.get("chunk_keys") or []:
        chunk_doc = session_store.get(k)
        if chunk_doc is not None:
            session_store.set(k, chunk_doc)


def delete_document_session_with_chunks(session_id: str) -> None:
    data = session_store.get(session_id)
    if data:
        if data.get("document_type") == "invoice":
            sd = data.get("structured_data") or {}
            reg_key = _build_registry_key(
                data.get("owner_id") or "anon",
                (sd.get("vendor") or {}).get("name"),
                sd.get("invoice_number"),
            )
            _remove_duplicate_occurrence(reg_key, session_id)
            pending = data.get("pending_registry_sync") or {}
            for k in list(pending.get("stale_keys") or []) + [pending.get("new_key")]:
                if k and k != reg_key:
                    _remove_duplicate_occurrence(k, session_id)
        for k in (data.get("raw_manifest") or {}).get("chunk_keys") or []:
            session_store.delete(k)
    session_store.delete(session_id)


def _build_registry_key(owner_scope: str, vendor_name: str | None, invoice_number: str | None) -> str | None:
    if not vendor_name or not invoice_number:
        return None
    norm_v = re.sub(r"[^a-z0-9]", "", vendor_name.lower())
    norm_i = re.sub(r"[^a-z0-9]", "", invoice_number.lower())
    if not norm_v or not norm_i:
        return None
    digest = hashlib.sha256(f"{owner_scope}\x00{norm_v}\x00{norm_i}".encode("utf-8")).hexdigest()
    return f"invidx_{digest}"


def _remove_duplicate_occurrence(reg_key: str | None, session_id: str) -> None:
    if not reg_key:
        return

    def _remove(cur: dict[str, Any]):
        occs = cur.get("occurrences") or []
        cur["occurrences"] = [o for o in occs if o.get("session_id") != session_id]
        return len(cur["occurrences"])

    try:
        _, remaining = _doc_registry.update(reg_key, _remove)
        if remaining == 0:
            _doc_registry.delete_if(reg_key, lambda d: not (d.get("occurrences") or []))
    except KeyError:
        pass


def _record_duplicate_invoice(
    owner_scope: str,
    vendor_name: str | None,
    invoice_number: str | None,
    session_id: str,
    filename: str,
    grand_total: str | None,
    uploaded_at: str,
) -> dict[str, Any]:
    reg_key = _build_registry_key(owner_scope, vendor_name, invoice_number)
    if not reg_key:
        return {"is_duplicate": False, "occurrences": [], "prior_session_id": None}

    def _append(cur: dict[str, Any]):
        occs = cur.setdefault("occurrences", [])
        prior = [o for o in occs if o.get("session_id") != session_id]
        if not any(o.get("session_id") == session_id for o in occs):
            occs.append({
                "session_id": session_id,
                "filename": filename,
                "grand_total": grand_total,
                "uploaded_at": uploaded_at,
            })
        return prior

    prior_occurrences: list[dict[str, Any]] = []
    for attempt in range(5):
        _doc_registry.ensure(reg_key, {"occurrences": []})
        try:
            _, prior_occurrences = _doc_registry.update(reg_key, _append)
            break
        except KeyError:
            if attempt == 4:
                raise
    return {
        "is_duplicate": len(prior_occurrences) > 0,
        "prior_session_id": prior_occurrences[0]["session_id"] if prior_occurrences else None,
        "occurrences": prior_occurrences,
    }


def _reconcile_registry_sync(session_id: str, doc: dict[str, Any]) -> dict[str, Any]:
    """
    Idempotently apply any durable `pending_registry_sync` recorded during PATCH.
    Safe against interruptions and concurrent PATCHes via `sync_id` CAS check.
    """
    current_doc = doc
    for _ in range(5):
        pending = current_doc.get("pending_registry_sync")
        if not pending:
            return current_doc

        new_key = pending.get("new_key")
        for stale_key in pending.get("stale_keys") or []:
            if stale_key and stale_key != new_key:
                _remove_duplicate_occurrence(stale_key, session_id)

        dup_check = _record_duplicate_invoice(
            owner_scope=pending.get("owner_scope") or "anon",
            vendor_name=pending.get("vendor_name"),
            invoice_number=pending.get("invoice_number"),
            session_id=session_id,
            filename=pending.get("filename") or "document",
            grand_total=pending.get("grand_total"),
            uploaded_at=pending.get("uploaded_at") or datetime.now(timezone.utc).isoformat(),
        )

        sync_id = pending.get("sync_id")

        def _finalize_sync(cur: dict[str, Any]):
            cur_pending = cur.get("pending_registry_sync")
            if not cur_pending or cur_pending.get("sync_id") != sync_id:
                return False
            cur["duplicate_check"] = dup_check
            val = cur.setdefault("validation", {})
            findings = [f for f in (val.get("findings") or []) if f.get("code") != "DUPLICATE_INVOICE_DETECTED"]
            if dup_check["is_duplicate"]:
                findings.append({
                    "code": "DUPLICATE_INVOICE_DETECTED",
                    "severity": "warning",
                    "field": "invoice_number",
                    "actual": pending.get("invoice_number"),
                    "message": (
                        f"Duplicate invoice detected for vendor '{pending.get('vendor_name')}' "
                        f"(prior session: {dup_check['prior_session_id']})."
                    ),
                })
            val["findings"] = findings
            val["warning_count"] = sum(1 for f in findings if f.get("severity") == "warning")
            val["needs_review"] = (
                val.get("error_count", 0) > 0
                or not val.get("tax_verified", False)
                or val["warning_count"] > 0
            )
            cur.pop("pending_registry_sync", None)
            return True

        try:
            current_doc, finalized = session_store.update(session_id, _finalize_sync)
        except KeyError:
            return current_doc
        if finalized:
            return current_doc
    return current_doc


def _public_doc_response(data: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in data.items() if k not in ("owner_id", "raw_manifest", "pending_registry_sync")}
    out["audit_integrity_ok"] = verify_audit_trail(data.get("audit_trail") or [])
    out["has_original_file"] = bool((data.get("raw_manifest") or {}).get("chunk_keys"))
    return out


@router.post("/documents/analyze")
async def analyze_document(file: UploadFile = File(...), request: Request = None):
    """
    Extract text (digital PDF or scanned PDF/image OCR), classify document type,
    extract Invoice/PO structured fields, run Decimal validation & duplicate detection.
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
    doc_type = classification["document_type"]

    structured_data: dict[str, Any] = {}
    field_confidence: dict[str, float] = {}
    if doc_type == "invoice":
        inv_model, field_confidence = extract_invoice(
            ocr_result.get("full_text", ""),
            file_bytes=file_bytes if ext == "pdf" else None,
            ocr_confidence=ocr_result.get("overall_confidence", 100.0),
        )
        structured_data = inv_model.model_dump(mode="json")
    elif doc_type == "purchase_order":
        po_model, field_confidence = extract_purchase_order(
            ocr_result.get("full_text", ""),
            file_bytes=file_bytes if ext == "pdf" else None,
            ocr_confidence=ocr_result.get("overall_confidence", 100.0),
        )
        structured_data = po_model.model_dump(mode="json")

    validation = validate_document_data(
        doc_type,
        structured_data,
        ocr_confidence=ocr_result.get("overall_confidence", 100.0),
    )

    session_id = session_store.create()
    user = current_user(request) if request else None
    owner_id = user.get("id") if user else None
    generated_at = datetime.now(timezone.utc).isoformat()

    raw_manifest = _save_raw_chunks(session_id, file_bytes, _MIME_BY_EXT.get(ext, "application/octet-stream"))

    duplicate_check = {"is_duplicate": False, "occurrences": [], "prior_session_id": None}
    if doc_type == "invoice":
        duplicate_check = _record_duplicate_invoice(
            owner_scope=owner_id or "anon",
            vendor_name=(structured_data.get("vendor") or {}).get("name"),
            invoice_number=structured_data.get("invoice_number"),
            session_id=session_id,
            filename=filename,
            grand_total=structured_data.get("grand_total"),
            uploaded_at=generated_at,
        )
        if duplicate_check["is_duplicate"]:
            validation["findings"].append({
                "code": "DUPLICATE_INVOICE_DETECTED",
                "severity": "warning",
                "field": "invoice_number",
                "actual": structured_data.get("invoice_number"),
                "message": f"Duplicate invoice detected for vendor '{(structured_data.get('vendor') or {}).get('name')}' (prior session: {duplicate_check['prior_session_id']}).",
            })
            validation["warning_count"] += 1
            validation["needs_review"] = True

    audit_trail: list[dict[str, Any]] = []
    append_audit_entry(
        audit_trail,
        event="extracted",
        actor_id=owner_id or "anonymous",
        actor_role=(user.get("role") if user else "anonymous"),
        details={"document_type": doc_type, "ocr_used": ocr_result["ocr_used"]},
    )
    append_audit_entry(
        audit_trail,
        event="validated",
        actor_id="system",
        actor_role="system",
        details={"math_verified": validation["math_verified"], "error_count": validation["error_count"]},
    )

    payload: dict[str, Any] = {
        "session_id": session_id,
        "version": 1,
        "analysis_type": "document",
        "filename": filename,
        "file_type": ocr_result["file_type"],
        "document_type": doc_type,
        "display_label": classification["display_label"],
        "classification": classification,
        "page_count": ocr_result["page_count"],
        "is_scanned_document": ocr_result["is_scanned_document"],
        "ocr_used": ocr_result["ocr_used"],
        "ocr_confidence": ocr_result["overall_confidence"],
        "full_text": ocr_result["full_text"],
        "pages": ocr_result["pages"],
        "warnings": ocr_result["warnings"],
        "structured_data": structured_data,
        "original_extracted": copy.deepcopy(structured_data),
        "field_confidence": field_confidence,
        "validation": validation,
        "duplicate_check": duplicate_check,
        "audit_trail": audit_trail,
        "raw_manifest": raw_manifest,
        "generated_at": generated_at,
    }
    if owner_id:
        payload["owner_id"] = owner_id

    session_store.set(session_id, payload)
    return _public_doc_response(payload)


@router.get("/documents/matches/{match_id}")
async def get_match_result(match_id: str, request: Request = None):
    """Retrieve a persisted two-way match result, verifying access on both source documents."""
    mdata = session_store.get(match_id)
    if mdata is None or mdata.get("analysis_type") != "document_match":
        raise HTTPException(status_code=404, detail="Match session not found or expired.")
    _check_session_access(mdata, request)

    # Verify authorization against BOTH source sessions if still active
    for src_key in ("invoice_session_id", "po_session_id"):
        src_sid = mdata.get(src_key)
        if src_sid:
            src_doc = session_store.get(src_sid)
            if src_doc:
                _check_session_access(src_doc, request)
    return {k: v for k, v in mdata.items() if k not in ("owner_id", "source_owner_ids")}


@router.get("/documents/matches/{match_id}/export")
async def export_match_result(
    match_id: str,
    format: str = Query(default="json", pattern="^(json|pdf|xlsx)$"),
    request: Request = None,
):
    """Export two-way match report as JSON, PDF, or XLSX."""
    mdata = session_store.get(match_id)
    if mdata is None or mdata.get("analysis_type") != "document_match":
        raise HTTPException(status_code=404, detail="Match session not found or expired.")
    _check_session_access(mdata, request)
    for src_key in ("invoice_session_id", "po_session_id"):
        src_sid = mdata.get(src_key)
        if src_sid:
            src_doc = session_store.get(src_sid)
            if src_doc:
                _check_session_access(src_doc, request)

    if format == "json":
        content = build_document_json_bytes(mdata)
        return Response(
            content=content,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="match_{match_id}.json"'},
        )
    if format == "pdf":
        content = build_document_pdf_bytes(mdata)
        return Response(
            content=content,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="match_{match_id}.pdf"'},
        )
    content = build_document_xlsx_bytes(mdata)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="match_{match_id}.xlsx"'},
    )


@router.post("/documents/match")
async def match_documents(payload: TwoWayMatchRequest, request: Request = None):
    """Run globally optimal two-way matching between an Invoice session and a PO session."""
    inv_doc = session_store.get(payload.invoice_session_id)
    if inv_doc is None or inv_doc.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Invoice session not found or expired.")
    po_doc = session_store.get(payload.po_session_id)
    if po_doc is None or po_doc.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Purchase Order session not found or expired.")

    user_inv, admin_inv = _check_session_access(inv_doc, request)
    user_po, admin_po = _check_session_access(po_doc, request)

    if inv_doc.get("document_type") != "invoice":
        raise HTTPException(status_code=422, detail="invoice_session_id must reference an Invoice document.")
    if po_doc.get("document_type") != "purchase_order":
        raise HTTPException(status_code=422, detail="po_session_id must reference a Purchase Order document.")

    if inv_doc.get("pending_registry_sync"):
        inv_doc = _reconcile_registry_sync(payload.invoice_session_id, inv_doc)

    match_res = match_invoice_and_po(
        inv_doc.get("structured_data") or {},
        po_doc.get("structured_data") or {},
        tolerances=payload.tolerances,
    )

    match_id = session_store.create()
    actor = user_inv or user_po
    owner_id = actor.get("id") if actor else inv_doc.get("owner_id") or po_doc.get("owner_id")
    match_payload: dict[str, Any] = {
        "match_id": match_id,
        "analysis_type": "document_match",
        "invoice_session_id": payload.invoice_session_id,
        "po_session_id": payload.po_session_id,
        "tolerances": payload.tolerances.model_dump(mode="json"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        **match_res,
    }
    if owner_id:
        match_payload["owner_id"] = owner_id
    session_store.set(match_id, match_payload)

    # Record matching event in both source audit trails
    for sid, cross_admin in ((payload.invoice_session_id, admin_inv), (payload.po_session_id, admin_po)):
        def _log_match(cur, m_id=match_id, st=match_res["status"], ca=cross_admin):
            trail = cur.setdefault("audit_trail", [])
            append_audit_entry(
                trail,
                event="matched",
                actor_id=(actor.get("id") if actor else "anonymous"),
                actor_role=(actor.get("role") if actor else "anonymous"),
                details={"match_id": m_id, "status": st, "cross_owner_access": ca},
            )
        try:
            session_store.update(sid, _log_match)
        except KeyError:
            pass

    return {k: v for k, v in match_payload.items() if k != "owner_id"}


@router.get("/documents/{session_id}")
async def get_document_analysis(session_id: str, request: Request = None):
    """Retrieve a stored Phase 4A/4B document analysis session."""
    data = session_store.get(session_id)
    if data is None or data.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Document session not found or expired.")
    user, cross_admin = _check_session_access(data, request)
    if cross_admin and user:
        log.info("Administrator %s accessed document session %s owned by %s", user.get("id"), session_id, data.get("owner_id"))
    if data.get("pending_registry_sync"):
        data = _reconcile_registry_sync(session_id, data)
    return _public_doc_response(data)


@router.get("/documents/{session_id}/original")
async def get_original_document(session_id: str, request: Request = None):
    """Stream the original uploaded PDF/image bytes for this document session."""
    data = session_store.get(session_id)
    if data is None or data.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Document session not found or expired.")
    user, cross_admin = _check_session_access(data, request)
    if cross_admin and user:
        log.info("Administrator %s downloaded original file for session %s", user.get("id"), session_id)

    raw_manifest = data.get("raw_manifest") or {}
    raw_bytes = _load_raw_bytes(raw_manifest)
    safe_name = re.sub(r'[^A-Za-z0-9._\-]', '_', data.get("filename") or "document")
    return Response(
        content=raw_bytes,
        media_type=raw_manifest.get("mime_type", "application/octet-stream"),
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@router.patch("/documents/{session_id}/fields")
async def correct_document_fields(
    session_id: str,
    payload: DocumentCorrectionRequest,
    request: Request = None,
):
    """
    Apply manual user corrections with atomic integer-version CAS (`expected_version`).
    Retains `original_extracted` unchanged and appends to hash-chained `audit_trail`.
    """
    data = session_store.get(session_id)
    if data is None or data.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Document session not found or expired.")
    user, cross_admin = _check_session_access(data, request)

    def _apply_corrections(cur: dict[str, Any]):
        sd = cur.setdefault("structured_data", {})
        old_vendor = (sd.get("vendor") or {}).get("name")
        old_inv_no = sd.get("invoice_number")
        changes: list[dict[str, Any]] = []
        updates = payload.updates or {}

        for key, new_val in updates.items():
            if key in ("invoice_date_iso", "due_date_iso", "po_date_iso", "expected_delivery_date_iso"):
                date_field_name = key[:-4]
                df = sd.setdefault(date_field_name, {"raw": None, "iso": None, "confidence": 0.0, "ambiguous": True})
                old_iso = df.get("iso")
                parsed = parse_date_field(str(new_val) if new_val else None)
                if new_val and not parsed.iso:
                    raise HTTPException(status_code=422, detail=f"Invalid confirmed date format for {key}: '{new_val}'")
                df["iso"] = parsed.iso
                df["ambiguous"] = False
                df["confidence"] = 1.0
                changes.append({"field": f"{date_field_name}.iso", "old": old_iso, "new": df["iso"]})
            elif key in ("vendor_name", "supplier_name"):
                if new_val is not None:
                    if not isinstance(new_val, str) or not new_val.strip() or len(new_val.strip()) > 160:
                        raise HTTPException(status_code=422, detail=f"Invalid {key}: must be a non-empty string (<= 160 chars).")
                    new_val = new_val.strip()
                party_key = "vendor" if key == "vendor_name" else "supplier"
                p = sd.setdefault(party_key, {})
                changes.append({"field": f"{party_key}.name", "old": p.get("name"), "new": new_val})
                p["name"] = new_val
            elif key == "gstin":
                g = str(new_val).strip().upper() if new_val else None
                party_key = "vendor" if cur.get("document_type") == "invoice" else "supplier"
                p = sd.setdefault(party_key, {})
                old_g = p.get("tax_id")
                p["tax_id"] = g
                tids = sd.setdefault("tax_identifiers", [])
                if g and g not in tids:
                    tids.insert(0, g)
                changes.append({"field": "gstin", "old": old_g, "new": g})
            elif key in ("subtotal", "document_discount", "tax_total", "shipping_charges", "grand_total", "total_amount"):
                dec = to_decimal(new_val)
                if new_val is not None and new_val != "" and dec is None:
                    raise HTTPException(status_code=422, detail=f"Invalid numeric value for {key}: '{new_val}'")
                old_v = sd.get(key)
                sd[key] = fmt_dec(dec) if dec is not None else None
                changes.append({"field": key, "old": old_v, "new": sd[key]})
            elif key == "tax_mode":
                if new_val not in ("exclusive", "inclusive", "unknown"):
                    raise HTTPException(status_code=422, detail="tax_mode must be exclusive, inclusive, or unknown.")
                changes.append({"field": "tax_mode", "old": sd.get("tax_mode"), "new": new_val})
                sd["tax_mode"] = new_val
            elif key in ("invoice_number", "po_number"):
                if new_val is not None:
                    if not isinstance(new_val, str) or not new_val.strip() or len(new_val.strip()) > 80:
                        raise HTTPException(status_code=422, detail=f"Invalid {key}: must be a non-empty string (<= 80 chars).")
                    new_val = new_val.strip()
                changes.append({"field": key, "old": sd.get(key), "new": new_val})
                sd[key] = new_val
            elif key == "line_items":
                if not isinstance(new_val, list):
                    raise HTTPException(status_code=422, detail="line_items must be a list.")
                validated_items: list[dict[str, Any]] = []
                for idx, item in enumerate(new_val):
                    if not isinstance(item, dict):
                        raise HTTPException(status_code=422, detail=f"line_items[{idx}] must be an object.")
                    try:
                        model = DocumentLineItem.model_validate(item)
                    except ValidationError as exc:
                        raise HTTPException(status_code=422, detail=f"Invalid line_items[{idx}]: {exc.errors()[0]['msg']}") from exc
                    for num_field in ("quantity", "unit_price", "line_discount", "tax_rate", "tax_amount", "line_total"):
                        raw_num = getattr(model, num_field)
                        if raw_num is not None and to_decimal(raw_num) is None:
                            raise HTTPException(status_code=422, detail=f"Invalid decimal for line_items[{idx}].{num_field}: '{raw_num}'")
                    validated_items.append(model.model_dump(mode="json"))
                changes.append({"field": "line_items", "old_count": len(sd.get("line_items") or []), "new_count": len(validated_items)})
                sd["line_items"] = validated_items
            elif key in ("po_reference", "currency", "payment_terms", "delivery_terms", "ship_to"):
                changes.append({"field": key, "old": sd.get(key), "new": new_val})
                sd[key] = new_val
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported editable field: '{key}'")

        cur["validation"] = validate_document_data(
            cur.get("document_type", "unknown"),
            sd,
            ocr_confidence=cur.get("ocr_confidence", 100.0),
        )
        trail = cur.setdefault("audit_trail", [])
        append_audit_entry(
            trail,
            event="corrected",
            actor_id=(user.get("id") if user else "anonymous"),
            actor_role=(user.get("role") if user else "anonymous"),
            details={
                "changes": changes,
                "reason": payload.reason or "",
                "cross_owner_access": cross_admin,
            },
        )
        new_vendor = (sd.get("vendor") or {}).get("name")
        new_inv_no = sd.get("invoice_number")
        if cur.get("document_type") == "invoice":
            owner_scope = cur.get("owner_id") or "anon"
            old_key = _build_registry_key(owner_scope, old_vendor, old_inv_no)
            new_key = _build_registry_key(owner_scope, new_vendor, new_inv_no)
            existing_pending = cur.get("pending_registry_sync") or {}
            if old_key != new_key or existing_pending:
                stale_keys = [
                    k for k in dict.fromkeys(list(existing_pending.get("stale_keys") or []) + [old_key])
                    if k and k != new_key
                ]
                cur["pending_registry_sync"] = {
                    "sync_id": uuid.uuid4().hex,
                    "owner_scope": owner_scope,
                    "stale_keys": stale_keys,
                    "new_key": new_key,
                    "vendor_name": new_vendor,
                    "invoice_number": new_inv_no,
                    "filename": cur.get("filename") or "document",
                    "grand_total": sd.get("grand_total"),
                    "uploaded_at": cur.get("generated_at") or datetime.now(timezone.utc).isoformat(),
                }
        return {
            "old_vendor": old_vendor,
            "old_inv_no": old_inv_no,
            "new_vendor": new_vendor,
            "new_inv_no": new_inv_no,
        }

    try:
        updated_doc, _id_info = session_store.update_versioned(session_id, payload.expected_version, _apply_corrections)
    except VersionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError:
        raise HTTPException(status_code=404, detail="Document session not found or expired.")

    if updated_doc.get("pending_registry_sync"):
        updated_doc = _reconcile_registry_sync(session_id, updated_doc)

    _refresh_raw_chunks_ttl(updated_doc.get("raw_manifest"))
    return _public_doc_response(updated_doc)


@router.get("/documents/{session_id}/export")
async def export_document(
    session_id: str,
    format: str = Query(default="json", pattern="^(json|pdf|xlsx)$"),
    request: Request = None,
):
    """Export document intelligence session as JSON, PDF, or XLSX."""
    data = session_store.get(session_id)
    if data is None or data.get("analysis_type") != "document":
        raise HTTPException(status_code=404, detail="Document session not found or expired.")
    _check_session_access(data, request)
    if data.get("pending_registry_sync"):
        data = _reconcile_registry_sync(session_id, data)

    if format == "json":
        return Response(
            content=build_document_json_bytes(data),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="document_{session_id}.json"'},
        )
    if format == "pdf":
        return Response(
            content=build_document_pdf_bytes(data),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="document_{session_id}.pdf"'},
        )
    return Response(
        content=build_document_xlsx_bytes(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="document_{session_id}.xlsx"'},
    )
