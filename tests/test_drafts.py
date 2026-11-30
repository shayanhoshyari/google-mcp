"""Offline tests for plain-text and Markdown drafts, against a fake Gmail that stores the uploaded MIME."""

from __future__ import annotations

import base64
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest

from google_mcp import gmail

SOURCE = "Hi **Sam**,\n\nSee [the doc](https://example.com/doc).\n\n- one\n- two\n\nThanks,\nAlex"


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _payload(part: EmailMessage, part_id: str = "") -> dict[str, Any]:
    """Shape a parsed MIME tree like Gmail's format=full payload."""
    result: dict[str, Any] = {
        "partId": part_id,
        "mimeType": part.get_content_type(),
        "filename": part.get_filename() or "",
        "headers": [{"name": name, "value": str(value)} for name, value in part.items()],
        "body": {},
    }
    if part.is_multipart():
        children = list(part.iter_parts())
        result["parts"] = [_payload(child, f"{part_id}.{i}" if part_id else str(i)) for i, child in enumerate(children)]
    else:
        data = part.get_payload(decode=True) or b""
        result["body"] = {"data": _encode(data), "size": len(data)}
    return result


class FakeGmail:
    def __init__(self) -> None:
        self.raw: dict[str, bytes] = {}

    def message(self, draft_id: str = "d1") -> EmailMessage:
        return message_from_bytes(self.raw[draft_id], policy=policy.default)  # ty: ignore[invalid-return-type]

    def upload(self, method: str, url: str, *, metadata: dict[str, Any], media: bytes, media_type: str) -> dict:
        draft_id = metadata.get("id", "d1")
        self.raw[draft_id] = media
        return {"id": draft_id}

    def request(self, method: str, url: str, **_: Any) -> dict[str, Any]:
        draft_id = url.rsplit("/", 1)[-1]
        payload = _payload(self.message(draft_id))
        return {"id": draft_id, "message": {"id": f"m-{draft_id}", "payload": payload}}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGmail:
    google = FakeGmail()
    monkeypatch.setattr(gmail, "multipart_upload", google.upload)
    monkeypatch.setattr(gmail, "request", google.request)
    return google


def _parts(message: EmailMessage) -> dict[str, str]:
    return {
        part.get_content_type(): part.get_content()
        for part in message.walk()
        if part.get_content_type() in {"text/plain", "text/html"}
    }


def test_default_stays_plain_text(fake: FakeGmail) -> None:
    gmail.create_draft(body=SOURCE, to=["a@example.com"])
    message = fake.message()
    assert message.get_content_type() == "text/plain"
    assert message.get_content().rstrip("\n") == SOURCE


def test_markdown_draft_has_source_and_html(fake: FakeGmail) -> None:
    draft = gmail.create_draft(body=SOURCE, body_format="markdown", to=["a@example.com"])
    message = fake.message()
    assert message.get_content_type() == "multipart/alternative"
    parts = _parts(message)
    assert parts["text/plain"].rstrip("\n") == SOURCE
    html = parts["text/html"]
    assert "<strong>Sam</strong>" in html
    assert '<a href="https://example.com/doc">the doc</a>' in html
    assert "<li>one</li>" in html
    assert "Thanks,<br>" in html
    assert draft["body"] == SOURCE  # read_draft returns the Markdown source


def test_raw_html_is_shown_as_text(fake: FakeGmail) -> None:
    gmail.create_draft(body='Hi <img src="https://x.test/p.gif"> <b>x</b>', body_format="markdown", to=["a@x.test"])
    html = _parts(fake.message())["text/html"]
    assert "<img" not in html and "<b>" not in html
    assert "&lt;b&gt;x&lt;/b&gt;" in html


def test_markdown_with_attachment_nests_alternative(fake: FakeGmail, tmp_path: Path) -> None:
    file = tmp_path / "notes.txt"
    file.write_text("attached")
    draft = gmail.create_draft(body=SOURCE, body_format="markdown", to=["a@example.com"], attachments=[str(file)])
    message = fake.message()
    assert message.get_content_type() == "multipart/mixed"
    types = [part.get_content_type() for part in message.iter_parts()]
    assert types == ["multipart/alternative", "text/plain"]
    assert [item["filename"] for item in draft["attachments"]] == ["notes.txt"]
    assert draft["body"] == SOURCE


def test_update_with_markdown_body_replaces_it(fake: FakeGmail) -> None:
    gmail.create_draft(body="old", to=["a@example.com"])
    gmail.update_draft("d1", body="**new**", body_format="markdown")
    parts = _parts(fake.message())
    assert parts["text/plain"].strip() == "**new**"
    assert "<strong>new</strong>" in parts["text/html"]


def test_update_without_body_leaves_plain_text(fake: FakeGmail) -> None:
    gmail.create_draft(body=SOURCE, body_format="markdown", to=["a@example.com"])
    gmail.update_draft("d1", subject="Changed")
    message = fake.message()
    assert message.get_content_type() == "text/plain"
    assert message.get_content().rstrip("\n") == SOURCE
    assert message["Subject"] == "Changed"


def test_body_format_needs_body(fake: FakeGmail) -> None:
    gmail.create_draft(body="x", to=["a@example.com"])
    with pytest.raises(ValueError, match="body_format"):
        gmail.update_draft("d1", subject="s", body_format="markdown")


def test_unknown_body_format_is_rejected(fake: FakeGmail) -> None:
    with pytest.raises(ValueError, match="body_format"):
        gmail.create_draft(body="x", body_format="html", to=["a@example.com"])
