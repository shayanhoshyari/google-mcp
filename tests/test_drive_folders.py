"""Offline tests for create_folder, with Google requests replaced by a fake."""

from __future__ import annotations

from typing import Any

import pytest

from google_mcp import drive

FOLDER = {"id": "p1", "name": "Listing", "mimeType": drive.FOLDER_MIME}
FILE = {"id": "f1", "name": "scan.pdf", "mimeType": "application/pdf"}
TRASHED = {"id": "t1", "name": "Old", "mimeType": drive.FOLDER_MIME, "trashed": True}
SHORTCUT = {"id": "s1", "name": "Link", "mimeType": drive.SHORTCUT_MIME, "shortcutDetails": {"targetId": "p1"}}


class FakeGoogle:
    def __init__(self) -> None:
        self.files = {"p1": FOLDER, "f1": FILE, "t1": TRASHED, "s1": SHORTCUT}
        self.found: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, url, params, json_body))
        if method == "POST":
            return {"id": "new", **(json_body or {})}
        if url == f"{drive.BASE_URL}/files":
            return {"files": self.found}
        return self.files[url.rsplit("/", 1)[1]]

    def posts(self) -> list[dict[str, Any] | None]:
        return [body for method, _, _, body in self.calls if method == "POST"]

    def query(self) -> str:
        return next(p["q"] for m, u, p, _ in self.calls if m == "GET" and u.endswith("/files") and p)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
    google = FakeGoogle()
    monkeypatch.setattr(drive, "request", google.request)
    monkeypatch.setattr(drive, "_default_folder", lambda: "default")
    return google


def test_creates_with_marker_and_parent(fake: FakeGoogle) -> None:
    result = drive.create_folder("  Photos  ", "p1")
    assert fake.posts() == [
        {"name": "Photos", "mimeType": drive.FOLDER_MIME, "parents": ["p1"], "appProperties": {"google_mcp": "created"}}
    ]
    assert result["id"] == "new"
    assert result["created_by_app"] is True
    assert result["existed"] is False


def test_returns_existing_folder_without_post(fake: FakeGoogle) -> None:
    fake.found = [{"id": "mine", "name": "Photos", "mimeType": drive.FOLDER_MIME}, {"id": "other"}]
    result = drive.create_folder("Photos", "p1")
    assert fake.posts() == []
    assert result["id"] == "mine"
    assert result["existed"] is True
    assert result["created_by_app"] is False


def test_default_parent_is_agent_uploads(fake: FakeGoogle) -> None:
    drive.create_folder("Photos")
    assert fake.posts()[0]["parents"] == ["default"]  # type: ignore[index]
    assert "'default' in parents" in fake.query()


@pytest.mark.parametrize(("parent", "message"), [("f1", "not a folder"), ("t1", "trash"), ("s1", "p1")])
def test_refuses_bad_parent_before_post(fake: FakeGoogle, parent: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        drive.create_folder("Photos", parent)
    assert fake.posts() == []


@pytest.mark.parametrize("name", ["", "   ", "x" * 256, "a\nb", "a\x00b", "a\x7fb"])
def test_rejects_bad_names(fake: FakeGoogle, name: str) -> None:
    with pytest.raises(ValueError):
        drive.create_folder(name, "p1")
    assert fake.calls == []


def test_slash_allowed_and_escaped_query(fake: FakeGoogle) -> None:
    drive.create_folder("Bob's \\ 2026/01", "p1")
    assert "name = 'Bob\\'s \\\\ 2026/01'" in fake.query()
    assert fake.posts()[0]["name"] == "Bob's \\ 2026/01"  # type: ignore[index]
