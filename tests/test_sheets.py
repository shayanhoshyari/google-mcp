"""Offline tests for the Sheets tools and update_file renames, with Google requests replaced by a fake."""

from __future__ import annotations

from typing import Any

import pytest

from google_mcp import drive, sheets
from google_mcp.google_api import GoogleAPIError

SHEET = {"id": "s1", "name": "Bookkeeping", "mimeType": drive.SHEET_MIME, "appProperties": {"google_mcp": "created"}}
USER_SHEET = {"id": "u1", "name": "Mine", "mimeType": drive.SHEET_MIME}
GRID = {
    "sheets": [
        {"properties": {"sheetId": 7, "title": "Daily Usage", "gridProperties": {"rowCount": 10, "columnCount": 3}}},
        {"properties": {"sheetId": 8, "title": "Rates", "gridProperties": {"rowCount": 5, "columnCount": 2}}},
    ]
}


class FakeGoogle:
    def __init__(self) -> None:
        self.files = {"s1": SHEET, "u1": USER_SHEET}
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []
        self.values: list[list[Any]] = []
        self.error: GoogleAPIError | None = None

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, url, params, json_body))
        if url.startswith(drive.BASE_URL):
            file_id = url.rsplit("/", 1)[1]
            if file_id not in self.files:
                raise GoogleAPIError("HTTP 404", status=404)
            if method == "PATCH":
                return {**self.files[file_id], **(json_body or {})}
            return self.files[file_id]
        if self.error:
            raise self.error
        if url.endswith(":batchUpdate"):
            return {}
        if "/values/" in url and method == "GET":
            return {"range": "'Daily Usage'!A1:C3", "values": self.values}
        if "/values/" in url:
            return {"updatedRange": "'Daily Usage'!A11:C11", "updatedRows": 1, "updatedColumns": 3, "updatedCells": 3}
        return GRID

    def sheets_calls(self) -> list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]]:
        return [call for call in self.calls if call[1].startswith(sheets.BASE_URL)]


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
    fake = FakeGoogle()
    monkeypatch.setattr(drive, "request", fake.request)
    monkeypatch.setattr(sheets, "request", fake.request)
    return fake


# A1 ranges


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Daily Usage!A1:F", "'Daily Usage'!A1:F"),
        ("'Daily Usage'!A1:F", "'Daily Usage'!A1:F"),
        ("Bob's Rates!B2", "'Bob''s Rates'!B2"),
        ("'Bob''s Rates'!B2", "'Bob''s Rates'!B2"),
        ("Wow!Tab!A1", "'Wow!Tab'!A1"),
        ("A1:C10", "A1:C10"),
        ("Daily Usage", "Daily Usage"),
        ("  Sheet1!A1  ", "'Sheet1'!A1"),
    ],
)
def test_a1_range_quotes_tab_names(given: str, expected: str) -> None:
    assert sheets.a1_range(given) == expected


@pytest.mark.parametrize("given", ["", "   ", "!A1", "Tab!"])
def test_a1_range_rejects_malformed(given: str) -> None:
    with pytest.raises(ValueError):
        sheets.a1_range(given)


def test_range_is_percent_encoded_in_the_url(google: FakeGoogle) -> None:
    sheets.read_range("s1", "Bob's Rates!A1:B")
    url = google.sheets_calls()[0][1]
    assert url.endswith("/s1/values/%27Bob%27%27s%20Rates%27%21A1%3AB")


# read_range


@pytest.mark.parametrize(
    ("render", "option"),
    [
        (None, "FORMATTED_VALUE"),
        ("value", "FORMATTED_VALUE"),
        ("formula", "FORMULA"),
        ("unformatted", "UNFORMATTED_VALUE"),
    ],
)
def test_render_mapping(google: FakeGoogle, render: str | None, option: str) -> None:
    result = sheets.read_range("s1", "A1:C3", render)
    assert google.sheets_calls()[0][2] == {"valueRenderOption": option, "majorDimension": "ROWS"}
    assert result["render"] == (render or "value")


def test_unknown_render_is_refused_before_any_call(google: FakeGoogle) -> None:
    with pytest.raises(ValueError, match="render must be one of"):
        sheets.read_range("s1", "A1", "html")
    assert google.calls == []


def test_cell_cap_cuts_at_a_row_boundary(google: FakeGoogle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sheets, "MAX_CELLS", 5)
    google.values = [[1, 2], [3, 4], [5, 6], [7]]
    result = sheets.read_range("s1", "A1:B4")
    assert result["values"] == [[1, 2], [3, 4]]
    assert result["truncated"] is True and result["returned_rows"] == 2 and result["total_rows"] == 4


def test_cell_cap_cuts_a_single_long_row() -> None:
    assert sheets._capped([list(range(8))], limit=5) == ([[0, 1, 2, 3, 4]], True)


def test_under_the_cap_is_not_marked(google: FakeGoogle) -> None:
    google.values = [["a", "b"]]
    assert "truncated" not in sheets.read_range("s1", "A1:B1")


def test_non_sheet_read_names_the_problem(google: FakeGoogle) -> None:
    google.files["csv"] = {"id": "csv", "name": "plain.csv", "mimeType": "text/csv"}
    google.error = GoogleAPIError("HTTP 400", status=400, detail="Request contains an invalid argument.")
    with pytest.raises(ValueError, match="not a Google Sheet"):
        sheets.read_range("csv", "A1")


# write_range


def test_write_refuses_a_sheet_the_app_did_not_create(google: FakeGoogle) -> None:
    with pytest.raises(ValueError, match="only modify files it created"):
        sheets.write_range("u1", "A1", [["x"]])
    assert google.sheets_calls() == []


def test_write_sends_user_entered_rows(google: FakeGoogle) -> None:
    result = sheets.write_range("s1", "Daily Usage!A5", [["2026-11-08", 12.5, "=B5*'Rates'!B1"]])
    method, url, params, body = google.sheets_calls()[-1]
    assert method == "PUT" and url.endswith("/values/%27Daily%20Usage%27%21A5")
    assert params == {"valueInputOption": "USER_ENTERED"}
    assert body == {"majorDimension": "ROWS", "values": [["2026-11-08", 12.5, "=B5*'Rates'!B1"]]}
    assert result["updated_cells"] == 3
    assert not any(call[1].endswith(":batchUpdate") for call in google.calls)


@pytest.mark.parametrize(
    ("range_", "rows", "expected"),
    [
        ("Daily Usage!A11", [["a", "b"]], [(7, "ROWS", 1)]),
        ("Daily Usage!B9:B", [["a", "b", "c"], ["d"], ["e"]], [(7, "ROWS", 1), (7, "COLUMNS", 1)]),
        ("Rates!A1", [[1, 2, 3]], [(8, "COLUMNS", 1)]),
        ("A10", [[1], [2]], [(7, "ROWS", 1)]),
        ("Rates", [[1]] * 7, [(8, "ROWS", 2)]),
    ],
)
def test_write_past_the_grid_adds_rows_and_columns_first(
    google: FakeGoogle, range_: str, rows: list[list[Any]], expected: list[tuple[int, str, int]]
) -> None:
    sheets.write_range("s1", range_, rows)
    grows = [call for call in google.calls if call[1].endswith(":batchUpdate")]
    assert len(grows) == 1
    body = grows[0][3] or {}
    appended = [
        (r["appendDimension"]["sheetId"], r["appendDimension"]["dimension"], r["appendDimension"]["length"])
        for r in body["requests"]
    ]
    assert appended == expected
    assert google.calls[-1][0] == "PUT"


@pytest.mark.parametrize("values", [[], [["ok"], "row"], [[{"a": 1}]], "x"])
def test_write_validates_values_before_any_call(google: FakeGoogle, values: Any) -> None:
    with pytest.raises(ValueError):
        sheets.write_range("s1", "A1", values)
    assert google.calls == []


# Error mapping


@pytest.mark.parametrize(
    ("exc", "write", "message"),
    [
        (GoogleAPIError("x", status=403, reasons=("SERVICE_DISABLED",)), False, "Sheets API is not enabled"),
        (GoogleAPIError("x", status=403, reasons=("accessNotConfigured",)), True, "Sheets API is not enabled"),
        (GoogleAPIError("x", status=403, reasons=("ACCESS_TOKEN_SCOPE_INSUFFICIENT",)), False, "google-mcp auth"),
        (GoogleAPIError("x", status=403, reasons=("PERMISSION_DENIED",)), True, "only modify files it created"),
        (GoogleAPIError("x", status=404), False, "not found"),
    ],
)
def test_error_mapping(exc: GoogleAPIError, write: bool, message: str) -> None:
    text = sheets._friendly(exc, write=write)
    assert text is not None and message in text and f"HTTP {exc.status}" in text


def test_disabled_api_message_reaches_the_caller(google: FakeGoogle) -> None:
    google.error = GoogleAPIError("raw", status=403, reasons=("SERVICE_DISABLED",))
    with pytest.raises(GoogleAPIError, match="Enable it under APIs & Services"):
        sheets.get_spreadsheet("s1")


def test_unknown_errors_are_kept() -> None:
    assert sheets._friendly(GoogleAPIError("x", status=400, detail="Unable to parse range"), write=False) is None
    assert sheets._friendly(GoogleAPIError("x", status=403, reasons=("rateLimitExceeded",)), write=True) is None


# get_spreadsheet


def test_get_spreadsheet_lists_tabs(google: FakeGoogle) -> None:
    result = sheets.get_spreadsheet("s1")
    assert result["created_by_app"] is True
    assert result["sheets"][0] == {"title": "Daily Usage", "sheet_id": 7, "rows": 10, "columns": 3}


# update_file renames


def test_rename_only_patches_metadata(google: FakeGoogle) -> None:
    assert drive.update_file("s1", name="Bookkeeping (old)")["name"] == "Bookkeeping (old)"
    method, _, _, body = google.calls[-1]
    assert method == "PATCH" and body == {"name": "Bookkeeping (old)"}


def test_rename_refuses_files_the_app_did_not_create(google: FakeGoogle) -> None:
    with pytest.raises(ValueError, match="only modify files it created"):
        drive.update_file("u1", name="x")
    assert [call[0] for call in google.calls] == ["GET"]


def test_update_file_needs_path_or_name(google: FakeGoogle) -> None:
    with pytest.raises(ValueError, match="path"):
        drive.update_file("s1")
    assert google.calls == []
