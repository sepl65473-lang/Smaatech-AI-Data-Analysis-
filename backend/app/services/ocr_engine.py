"""
OCR & Document Text Extraction Engine — Phase 4A

Supports:
  - Digital PDFs (native text via pdfplumber)
  - Scanned PDFs (pdf2image rasterization + Tesseract OCR fallback per page)
  - Image uploads (PNG, JPG, JPEG, TIFF/TIF) with EXIF/OSD rotation & contrast preprocessing

Resource limits & safety:
  - Enforces MAX_OCR_PAGES, OCR_DPI, and per-page Tesseract timeout
  - Processes bytes in-memory; any temporary artifacts are cleaned up in finally blocks
  - Gracefully reports warnings if system Tesseract/Poppler binaries are unavailable
"""

from __future__ import annotations

import io
import logging
import os
import re
from typing import Any

import pdfplumber
from PIL import Image, ImageFilter, ImageOps, ImageSequence

log = logging.getLogger(__name__)

SUPPORTED_DOCUMENT_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "tiff", "tif"}
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "tiff", "tif"}

MIN_NATIVE_CHARS_PER_PAGE = 25
MAX_OCR_PAGES = int(os.getenv("MAX_OCR_PAGES", "20"))
OCR_DPI = min(int(os.getenv("OCR_DPI", "200")), 300)
OCR_PAGE_TIMEOUT_SEC = int(os.getenv("OCR_PAGE_TIMEOUT_SEC", "25"))


def _get_extension(filename: str) -> str:
    _, ext = os.path.splitext((filename or "").lower())
    return ext.lstrip(".")


def _validate_magic_bytes(file_bytes: bytes, ext: str) -> None:
    if not file_bytes:
        raise ValueError("Uploaded file is empty.")
    if ext == "pdf":
        if not file_bytes[:1024].lstrip().startswith(b"%PDF"):
            raise ValueError("Invalid PDF file header.")
    elif ext == "png":
        if not file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Invalid PNG file header.")
    elif ext in ("jpg", "jpeg"):
        if not file_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("Invalid JPEG file header.")
    elif ext in ("tiff", "tif"):
        if not (file_bytes.startswith(b"II*\x00") or file_bytes.startswith(b"MM\x00*")):
            raise ValueError("Invalid TIFF file header.")
    else:
        raise ValueError(
            f"Unsupported document format '.{ext}'. Supported: PDF, PNG, JPG, JPEG, TIFF."
        )


def preprocess_image_for_ocr(img: Image.Image) -> tuple[Image.Image, list[str]]:
    """
    Normalize orientation, upscale small scans, and enhance contrast for low-quality scans.
    Returns (processed_image, warnings).
    """
    warnings: list[str] = []
    img = ImageOps.exif_transpose(img)

    if img.mode not in ("L", "RGB"):
        img = img.convert("RGB")

    # Upscale low-resolution scans so Tesseract has enough pixel density
    w, h = img.size
    if w <= 0 or h <= 0:
        raise ValueError("Image has invalid dimensions.")
    if min(w, h) < 900:
        scale = min(2.0, 900.0 / float(min(w, h)))
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.BICUBIC)
        warnings.append("Low-resolution image upscaled for OCR readability.")

    gray = img.convert("L")
    enhanced = ImageOps.autocontrast(gray, cutoff=1)
    enhanced = enhanced.filter(ImageFilter.SHARPEN)
    return enhanced, warnings


def _detect_and_fix_osd_rotation(img: Image.Image, pytesseract_mod: Any) -> tuple[Image.Image, list[str]]:
    """Use Tesseract OSD to correct 90/180/270-degree rotated scans when detectable."""
    warnings: list[str] = []
    try:
        osd = pytesseract_mod.image_to_osd(img, timeout=OCR_PAGE_TIMEOUT_SEC)
        match = re.search(r"Rotate:\s*(\d+)", str(osd))
        if match:
            angle = int(match.group(1))
            if angle in (90, 180, 270):
                img = img.rotate(-angle, expand=True)
                warnings.append(f"Auto-rotated page by {angle} degrees based on orientation detection.")
    except Exception:
        # OSD often fails on sparse/short pages; safe to continue without rotation
        pass
    return img, warnings


def _run_tesseract_on_image(img: Image.Image) -> tuple[str, float, list[str]]:
    """
    Run Tesseract OCR on a Pillow image.
    Returns (text, confidence_0_to_100, warnings).
    """
    import pytesseract

    processed, warnings = preprocess_image_for_ocr(img)
    try:
        processed, rot_warnings = _detect_and_fix_osd_rotation(processed, pytesseract)
        warnings.extend(rot_warnings)

        data = pytesseract.image_to_data(
            processed,
            output_type=pytesseract.Output.DICT,
            timeout=OCR_PAGE_TIMEOUT_SEC,
        )
        words: list[str] = []
        confs: list[float] = []
        texts = data.get("text", [])
        raw_confs = data.get("conf", [])
        for word, conf in zip(texts, raw_confs):
            w_clean = str(word or "").strip()
            if w_clean:
                words.append(w_clean)
            try:
                c_val = float(conf)
                if c_val >= 0:
                    confs.append(c_val)
            except (TypeError, ValueError):
                continue

        # Also get layout-preserving string if available
        full_text = pytesseract.image_to_string(processed, timeout=OCR_PAGE_TIMEOUT_SEC).strip()
        if not full_text and words:
            full_text = " ".join(words)

        avg_conf = round(sum(confs) / len(confs), 2) if confs else (50.0 if full_text else 0.0)
        if avg_conf < 60.0 and full_text:
            warnings.append(f"Low OCR confidence ({avg_conf:.1f}%). Scan quality may be degraded.")
        elif not full_text:
            warnings.append("No readable text detected on this page.")

        return full_text, avg_conf, warnings
    except pytesseract.TesseractNotFoundError:
        warnings.append("Tesseract OCR binary is not installed on this server.")
        return "", 0.0, warnings
    except RuntimeError as exc:
        warnings.append(f"OCR processing timed out or failed: {exc}")
        return "", 0.0, warnings
    except Exception as exc:
        warnings.append(f"OCR error: {exc}")
        return "", 0.0, warnings


def extract_document_text(file_bytes: bytes, filename: str) -> dict:
    """
    Extract text and page-level metadata from a PDF or image document.

    Returns dict:
        filename            - original filename
        file_type           - 'pdf' | 'image'
        page_count          - total pages processed
        is_scanned_document - True if any page required OCR
        ocr_used            - True if OCR ran
        overall_confidence  - average confidence (0-100)
        full_text           - concatenated text across all pages
        pages               - list of {page_number, text, is_scanned, confidence, char_count, warnings}
        warnings            - aggregated unique warnings
    """
    ext = _get_extension(filename)
    _validate_magic_bytes(file_bytes, ext)

    if ext in IMAGE_EXTENSIONS:
        return _extract_from_image(file_bytes, filename, ext)
    return _extract_from_pdf(file_bytes, filename)


def _extract_from_image(file_bytes: bytes, filename: str, ext: str) -> dict:
    pages: list[dict] = []
    all_warnings: list[str] = []

    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            frames = list(ImageSequence.Iterator(img))
            if not frames:
                raise ValueError("Image contains no readable frames.")
            if len(frames) > MAX_OCR_PAGES:
                all_warnings.append(
                    f"Document has {len(frames)} pages; truncated to {MAX_OCR_PAGES} pages."
                )
                frames = frames[:MAX_OCR_PAGES]

            for idx, frame in enumerate(frames, start=1):
                frame_copy = frame.copy()
                try:
                    text, conf, p_warnings = _run_tesseract_on_image(frame_copy)
                finally:
                    frame_copy.close()
                pages.append({
                    "page_number": idx,
                    "text": text,
                    "is_scanned": True,
                    "confidence": conf,
                    "char_count": len(text),
                    "warnings": p_warnings,
                })
                all_warnings.extend(p_warnings)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not decode {ext.upper()} image: {exc}") from exc

    full_text = "\n\n".join(p["text"] for p in pages if p["text"]).strip()
    confs = [p["confidence"] for p in pages]
    overall_conf = round(sum(confs) / len(confs), 2) if confs else 0.0

    return {
        "filename": filename,
        "file_type": "image",
        "page_count": len(pages),
        "is_scanned_document": True,
        "ocr_used": True,
        "overall_confidence": overall_conf,
        "full_text": full_text,
        "pages": pages,
        "warnings": list(dict.fromkeys(all_warnings)),
    }


def _extract_from_pdf(file_bytes: bytes, filename: str) -> dict:
    pages: list[dict] = []
    all_warnings: list[str] = []
    scanned_page_indices: list[int] = []

    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            total_pages = len(pdf.pages)
            if total_pages == 0:
                raise ValueError("PDF contains zero pages.")
            if total_pages > MAX_OCR_PAGES:
                all_warnings.append(
                    f"PDF has {total_pages} pages; processing capped at {MAX_OCR_PAGES} pages."
                )
                total_pages = MAX_OCR_PAGES

            for idx in range(total_pages):
                page = pdf.pages[idx]
                native_text = (page.extract_text() or "").strip()
                if len(native_text) >= MIN_NATIVE_CHARS_PER_PAGE:
                    pages.append({
                        "page_number": idx + 1,
                        "text": native_text,
                        "is_scanned": False,
                        "confidence": 100.0,
                        "char_count": len(native_text),
                        "warnings": [],
                    })
                else:
                    scanned_page_indices.append(idx + 1)
                    pages.append({
                        "page_number": idx + 1,
                        "text": native_text,
                        "is_scanned": True,
                        "confidence": 0.0,
                        "char_count": len(native_text),
                        "warnings": [],
                    })
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not parse PDF file: {exc}") from exc

    ocr_used = False
    if scanned_page_indices:
        ocr_used = True
        try:
            from pdf2image import convert_from_bytes
            from pdf2image.exceptions import PDFInfoNotInstalledError, PDFPageCountError

            poppler_path = os.getenv("POPPLER_PATH") or None
            for page_no in scanned_page_indices:
                rendered_imgs = []
                try:
                    rendered_imgs = convert_from_bytes(
                        file_bytes,
                        dpi=OCR_DPI,
                        first_page=page_no,
                        last_page=page_no,
                        poppler_path=poppler_path,
                    )
                    if rendered_imgs:
                        ocr_text, ocr_conf, p_warnings = _run_tesseract_on_image(rendered_imgs[0])
                        page_entry = pages[page_no - 1]
                        if len(ocr_text) > len(page_entry["text"]):
                            page_entry["text"] = ocr_text
                            page_entry["char_count"] = len(ocr_text)
                        page_entry["confidence"] = ocr_conf
                        page_entry["warnings"].extend(p_warnings)
                        all_warnings.extend(p_warnings)
                except (PDFInfoNotInstalledError, PDFPageCountError) as exc:
                    msg = f"Poppler PDF renderer unavailable for OCR on page {page_no}: {exc}"
                    pages[page_no - 1]["warnings"].append(msg)
                    all_warnings.append(msg)
                    break
                finally:
                    for im in rendered_imgs:
                        try:
                            im.close()
                        except Exception:
                            pass
        except Exception as exc:
            msg = f"OCR rendering failed: {exc}"
            all_warnings.append(msg)
            for page_no in scanned_page_indices:
                pages[page_no - 1]["warnings"].append(msg)

    full_text = "\n\n".join(p["text"] for p in pages if p["text"]).strip()
    if not full_text:
        all_warnings.append("No extractable text found in document (blank or unreadable scan).")

    confs = [p["confidence"] for p in pages]
    overall_conf = round(sum(confs) / len(confs), 2) if confs else 0.0

    return {
        "filename": filename,
        "file_type": "pdf",
        "page_count": len(pages),
        "is_scanned_document": bool(scanned_page_indices),
        "ocr_used": ocr_used,
        "overall_confidence": overall_conf,
        "full_text": full_text,
        "pages": pages,
        "warnings": list(dict.fromkeys(all_warnings)),
    }
