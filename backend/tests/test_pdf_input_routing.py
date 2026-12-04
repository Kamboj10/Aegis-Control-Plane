from __future__ import annotations

import io


def test_pdf_extraction_and_local_model(tmp_path):
    from pypdf import PdfWriter

    from app.api.files import extract_text

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)

    out = extract_text("doc.pdf", buf.getvalue())
    assert out["filename"] == "doc.pdf"
    assert out["page_count"] == 1
    assert out["provider"] == "local"
    assert out["model"] == "gemma3:1b"
    assert out["model_hint"] == "local"
    assert isinstance(out["extracted_text"], str)


def test_document_qa_routes_to_local_ollama_not_cloud():
    from app.router.classifier import InputClassifier

    c = InputClassifier().classify(
        text="what is inside the attached document?",
        context={"attachments": [{"name": "report.pdf", "kind": "file"}]},
        requested_model="gemma3:1b",
    )
    assert c.has_pdf_or_document is True
    assert c.task == "document_qa"
    assert c.force_local is True
    assert c.has_cloud_override is False


def test_attached_pdf_marker_forces_local():
    from app.router.classifier import InputClassifier

    c = InputClassifier().classify(
        text="[ATTACHED_PDF]\nsummarize\n--- BEGIN ATTACHED DOCUMENT: a.pdf ---\nhello\n--- END ATTACHED DOCUMENT ---",
        requested_model="auto",
    )
    assert c.task == "document_qa"
    assert c.force_local is True
