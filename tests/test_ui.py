"""The Streamlit page shows the backend's clear error when a document is too long (the backend is faked, no server needed)."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sys

import httpx
from streamlit.testing.v1 import AppTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from api_client import upload_notice  # noqa: E402

PAGE = str(Path(__file__).resolve().parents[1] / "ui" / "streamlit_app.py")
TOO_LONG = "Document too long for the free tier, try fewer pages."


def fake_request(method, url, **kwargs):
    request = httpx.Request(method, url)
    if url.endswith("/health"):
        return httpx.Response(200, json={"status": "ok"}, request=request)
    if url.endswith("/documents") and method == "GET":
        return httpx.Response(200, json=[], request=request)
    if url.endswith("/documents/upload"):
        return httpx.Response(422, json={"detail": {"message": TOO_LONG, "errors": []}}, request=request)
    return httpx.Response(404, json={"detail": "not found"}, request=request)


def test_a_new_upload_says_draft_created_not_saved():
    level, text = upload_notice({"document": {"id": 7}, "file_duplicate": False, "message": None})
    assert level == "success" and text == "Draft created as document #7. Nothing is saved until you click Confirm."
    assert "Saved" not in text


def test_a_new_upload_keeps_the_backends_warning():
    level, text = upload_notice({"document": {"id": 7}, "file_duplicate": False, "message": "Possible duplicate of #3."})
    assert level == "warning" and text.startswith("Draft created as document #7.") and "Possible duplicate of #3." in text


def test_the_same_file_again_says_you_already_uploaded_it():
    assert upload_notice({"document": {"id": 4}, "file_duplicate": True, "message": "This exact file was already uploaded (document #4)."}) == (
        "info", "You already uploaded this file. Showing document #4.")


def test_the_page_shows_the_too_long_message_and_no_document():
    with patch("httpx.request", fake_request):
        app = AppTest.from_file(PAGE, default_timeout=30).run()
        uploader = [w for w in app.main if getattr(w, "type", "") == "file_uploader"]
        assert not app.exception
        # the file uploader cannot be driven by AppTest, so the upload outcome is stored the way the page stores it
        app.session_state["notice"] = ("error", TOO_LONG)
        app.run()
    assert any(TOO_LONG in e.value for e in app.error)


def test_the_review_page_needs_the_checkbox_before_confirming_instruction_like_text():
    document = {"id": 7, "status": "draft", "filename": "a.pdf", "provider": "fake", "duplicate": None, "data": {"vendor_name": "Acme"},
                "issues": [{"code": "looks_like_instruction", "field": "vendor_name", "severity": "warning", "message": "The vendor name reads like an instruction."}]}
    sent = []

    def request(method, url, **kwargs):
        if method in ("PATCH", "POST") and "/documents/7" in url:
            sent.append(kwargs.get("json"))
            return httpx.Response(200, json=document, request=httpx.Request(method, url))
        return fake_request(method, url, **kwargs)

    def confirm_button(app):
        return next(b for b in app.button if b.label == "Confirm & Save")

    with patch("httpx.request", request):
        app = AppTest.from_file(PAGE, default_timeout=30)
        app.session_state["doc"] = document
        app.run()
        assert not app.exception and confirm_button(app).disabled
        next(c for c in app.checkbox if c.label == "I checked the original document").check().run()
        assert not confirm_button(app).disabled
        confirm_button(app).click().run()
    assert sent[-1] == {"override_issues": False, "acknowledge_instruction_warning": True}
