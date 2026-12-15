# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import io

import pytest
from pypdf import PdfWriter

from app.limits import FileInfo, LimitError, check_library_limits, inspect_file, safe_filename
from conftest import make_docx, make_pdf

LIMITS = {
    "max_file_mb": 1,
    "max_pages_per_document": 10,
    "max_documents": 2,
    "max_total_pages": 12,
    "max_files_per_request": 3,
}


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    return p


def test_pdf_pages_counted(tmp_path):
    info = inspect_file(write(tmp_path, "a.pdf", make_pdf(4)), "a.pdf")
    assert (info.kind, info.pages, info.pages_estimated) == ("pdf", 4, False)


def test_scanned_pdf_rejected(tmp_path):
    with pytest.raises(LimitError) as exc:
        inspect_file(write(tmp_path, "scan.pdf", make_pdf(3, text=False)), "scan.pdf")
    assert exc.value.code == "no_text_layer" and exc.value.http_status == 422


def test_short_text_pdf_accepted(tmp_path):
    # Like the W3C dummy.pdf: one page that only says "Dummy PDF file".
    info = inspect_file(write(tmp_path, "dummy.pdf", make_pdf(1, words="Dummy PDF file")), "dummy.pdf")
    assert info.pages == 1


def test_encrypted_pdf_rejected(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("secret")
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(LimitError) as exc:
        inspect_file(write(tmp_path, "enc.pdf", buf.getvalue()), "enc.pdf")
    assert exc.value.code == "encrypted_pdf"


def test_corrupt_and_mismatch(tmp_path):
    with pytest.raises(LimitError) as exc:
        inspect_file(write(tmp_path, "bad.pdf", b"%PDF-1.4\ngarbage"), "bad.pdf")
    assert exc.value.code == "corrupt_file"
    with pytest.raises(LimitError) as exc:
        inspect_file(write(tmp_path, "fake.pdf", b"hello"), "fake.pdf")
    assert exc.value.code == "type_mismatch"
    with pytest.raises(LimitError) as exc:
        inspect_file(write(tmp_path, "x.exe", b"MZ"), "x.exe")
    assert exc.value.code == "unsupported_format"


def test_docx_and_txt(tmp_path):
    assert inspect_file(write(tmp_path, "a.docx", make_docx(pages=3)), "a.docx").pages == 3
    est = inspect_file(write(tmp_path, "b.docx", make_docx(pages=None)), "b.docx")
    assert est.pages == 1 and est.pages_estimated
    txt = inspect_file(write(tmp_path, "c.txt", ("x" * 6001).encode()), "c.txt")
    assert (txt.pages, txt.pages_estimated) == (3, True)
    with pytest.raises(LimitError) as exc:
        inspect_file(write(tmp_path, "d.txt", b"\xff\xfe\x00b"), "d.txt")
    assert exc.value.code == "unsupported_format"


def test_library_limits():
    with pytest.raises(LimitError) as exc:
        check_library_limits(FileInfo("pdf", 11, False), LIMITS, 0, 0)
    assert exc.value.code == "too_many_pages" and exc.value.http_status == 413
    with pytest.raises(LimitError) as exc:
        check_library_limits(FileInfo("pdf", 2, False), LIMITS, 2, 2)
    assert exc.value.code == "too_many_documents"
    with pytest.raises(LimitError) as exc:
        check_library_limits(FileInfo("pdf", 5, False), LIMITS, 1, 8)
    assert exc.value.code == "corpus_too_large"


def test_safe_filename():
    assert safe_filename("../../etc/pass wd.PDF") == "pass wd.pdf"
    assert safe_filename("C:\\x\\Manual (rev 2).pdf") == "Manual _rev 2_.pdf"
    assert safe_filename("...") == "document"
