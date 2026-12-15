# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Upload validation: file type by content, page counts and limits.

Every rejection carries a machine-readable `code` so the UI can show a precise,
localized reason together with the current limits.
"""

from __future__ import annotations

import logging
import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

log = logging.getLogger("docassist.limits")

CHARS_PER_PAGE = 3000
KINDS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt"}
MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain; charset=utf-8",
}
HTTP_STATUS = {
    "file_too_large": 413,
    "too_many_files": 413,
    "corpus_too_large": 413,
    "too_many_documents": 413,
    "too_many_pages": 413,
}


@dataclass
class FileInfo:
    kind: str
    pages: int
    pages_estimated: bool


class LimitError(Exception):
    def __init__(self, code: str, message: str, **detail):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    @property
    def http_status(self) -> int:
        return HTTP_STATUS.get(self.code, 422)

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.detail}


def safe_filename(name: str) -> str:
    """Basename with a conservative character set (chatqna stores files by name)."""
    base = Path(name.replace("\\", "/")).name
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem).strip(" .") or "document"
    ext = re.sub(r"[^A-Za-z0-9]+", "", ext).lower()
    return f"{stem[:100]}.{ext}" if ext else stem[:100]


def _pdf_info(path: Path) -> FileInfo:
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception as exc:
                log.debug("pdf decrypt failed: %s", type(exc).__name__)
                ok = 0
            if not ok:
                raise LimitError("encrypted_pdf", "The PDF is password protected")
        pages = len(reader.pages)
        if pages == 0:
            raise LimitError("corrupt_file", "The PDF has no pages")
        sample = sorted({int(i * (pages - 1) / 9) for i in range(10)}) if pages > 10 else range(pages)
        text_pages = 0
        for i in sample:
            try:
                text = reader.pages[i].extract_text() or ""
            except Exception as exc:
                log.debug("pdf page %d text extraction failed: %s", i, type(exc).__name__)
                continue
            # Scans have no text or only stray glyphs (page numbers); short real text still counts.
            text_pages += sum(c.isalnum() for c in text) >= 5
    except LimitError:
        raise
    except (PdfReadError, ValueError, KeyError, OSError, TypeError, AttributeError) as exc:
        raise LimitError("corrupt_file", f"The PDF cannot be read ({type(exc).__name__})") from exc
    if text_pages * 2 < len(sample):
        raise LimitError(
            "no_text_layer",
            "The PDF has no text layer (scanned pages). OCR is not supported",
        )
    return FileInfo("pdf", pages, False)


def _docx_info(path: Path) -> FileInfo:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                raise LimitError("unsupported_format", "The file is not a Word document")
            body = zf.read("word/document.xml").decode("utf-8", "replace")
            app = zf.read("docProps/app.xml").decode("utf-8", "replace") if "docProps/app.xml" in names else ""
    except LimitError:
        raise
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        raise LimitError("corrupt_file", "The DOCX file cannot be read") from exc
    text = re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", body)).strip()
    if not text:
        raise LimitError("empty_document", "The document contains no text")
    match = re.search(r"<Pages>(\d+)</Pages>", app)
    if match and int(match.group(1)) > 0:
        return FileInfo("docx", int(match.group(1)), False)
    return FileInfo("docx", max(1, math.ceil(len(text) / CHARS_PER_PAGE)), True)


def _txt_info(path: Path) -> FileInfo:
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise LimitError("unsupported_format", "The text file is not UTF-8 text")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LimitError("unsupported_format", "The text file is not UTF-8 text") from exc
    if not text.strip():
        raise LimitError("empty_document", "The document contains no text")
    return FileInfo("txt", max(1, math.ceil(len(text) / CHARS_PER_PAGE)), True)


def inspect_file(path: Path, filename: str) -> FileInfo:
    """Detects the type from the content (the extension must agree) and counts pages."""
    ext = Path(filename).suffix.lower()
    kind = KINDS.get(ext)
    if kind is None:
        raise LimitError("unsupported_format", "Supported formats are PDF, DOCX and TXT", extension=ext or None)
    with path.open("rb") as f:
        head = f.read(1024)
    if head.startswith(b"%PDF-") or b"%PDF-" in head:
        detected = "pdf"
    elif head.startswith(b"PK\x03\x04"):
        detected = "docx"
    else:
        detected = "txt"
    if detected != kind:
        raise LimitError("type_mismatch", f"The file content is not {kind.upper()}", extension=ext, detected=detected)
    return {"pdf": _pdf_info, "docx": _docx_info, "txt": _txt_info}[kind](path)


def check_file_size(size: int, limits: dict) -> None:
    max_bytes = limits["max_file_mb"] * 1024 * 1024
    if size > max_bytes:
        raise LimitError("file_too_large", f"The file is larger than {limits['max_file_mb']} MB", bytes=size)


def check_library_limits(info: FileInfo, limits: dict, doc_count: int, total_pages: int) -> None:
    if info.pages > limits["max_pages_per_document"]:
        raise LimitError(
            "too_many_pages",
            f"The document has {info.pages} pages; the limit is {limits['max_pages_per_document']}",
            pages=info.pages,
        )
    if doc_count + 1 > limits["max_documents"]:
        raise LimitError("too_many_documents", f"The library is limited to {limits['max_documents']} documents")
    if total_pages + info.pages > limits["max_total_pages"]:
        raise LimitError(
            "corpus_too_large",
            f"The library would have {total_pages + info.pages} pages; the limit is {limits['max_total_pages']}",
            pages=info.pages,
        )
