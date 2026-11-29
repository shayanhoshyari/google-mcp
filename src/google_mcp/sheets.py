"""Google Sheets values: read any spreadsheet the user can see, write only spreadsheets the app created."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import quote

from google_mcp import drive
from google_mcp.google_api import GoogleAPIError, request
from google_mcp.utils import compact, require_text

BASE_URL = "https://sheets.googleapis.com/v4/spreadsheets"
ENABLE_URL = "https://console.cloud.google.com/apis/library/sheets.googleapis.com"

RENDER = {"value": "FORMATTED_VALUE", "formula": "FORMULA", "unformatted": "UNFORMATTED_VALUE"}
MAX_CELLS = 10_000

SPREADSHEET_FIELDS = (
    "spreadsheetId,spreadsheetUrl,properties(title,locale,timeZone),"
    "sheets(properties(sheetId,title,index,sheetType,gridProperties(rowCount,columnCount)))"
)

GRID_FIELDS = "sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)))"
START_CELL = re.compile(r"\$?([A-Za-z]*)\$?(\d*)")

DISABLED_REASONS = {"SERVICE_DISABLED", "accessNotConfigured"}

API_DISABLED = (
    "The Google Sheets API is not enabled in this Google Cloud project. Enable it under "
    f"APIs & Services → Library ({ENABLE_URL}), wait a minute, and retry."
)
NOT_AUTHORIZED = "Sheets access is not authorized yet; run `google-mcp auth`."
NOT_FOUND = "Spreadsheet not found or not visible to this account."
NOT_A_SHEET = "This file is not a Google Sheet; upload an .xlsx or .csv with upload_file(convert=true) to get one."


def _friendly(exc: GoogleAPIError, *, write: bool) -> str | None:
    """Return an actionable message for known Sheets errors, or None to keep the original."""
    reasons = set(exc.reasons)
    detail = exc.detail.lower()
    if exc.status == 403 and reasons & DISABLED_REASONS:
        text = API_DISABLED
    elif exc.status == 403 and (reasons & drive.SCOPE_REASONS or "insufficient authentication scopes" in detail):
        text = NOT_AUTHORIZED
    elif exc.status == 403 and write and not reasons & drive.RATE_LIMIT_REASONS:
        text = drive.APP_ONLY
    elif exc.status == 400 and "not supported for this document" in detail:
        text = NOT_A_SHEET
    elif exc.status == 404:
        text = NOT_FOUND
    else:
        return None
    reason = f", {exc.reasons[0]}" if exc.reasons else ""
    return f"{text} (HTTP {exc.status}{reason})"


@contextmanager
def _mapped(*, write: bool = False) -> Iterator[None]:
    try:
        yield
    except GoogleAPIError as exc:
        message = _friendly(exc, write=write)
        if message is None:
            raise
        raise GoogleAPIError(message, status=exc.status, reasons=exc.reasons, detail=exc.detail) from exc


def a1_range(value: str) -> str:
    """Return an A1 range with its tab name quoted when needed: `Daily Usage!A1:F` -> `'Daily Usage'!A1:F`.

    A range without `!` (a bare tab name or cells on the first tab) and an already quoted tab name are kept.
    """
    raw = require_text(value, "range")
    sheet, bang, cells = raw.rpartition("!")
    if not bang:
        return raw
    if not sheet or not cells:
        raise ValueError("range must look like 'Tab name'!A1:F, Tab!A1, or A1:F")
    if len(sheet) >= 2 and sheet.startswith("'") and sheet.endswith("'"):
        return raw
    return "'" + sheet.replace("'", "''") + "'!" + cells


def _url(spreadsheet_id: str, suffix: str = "") -> str:
    return f"{BASE_URL}/{quote(spreadsheet_id, safe='')}{suffix}"


def _values_url(spreadsheet_id: str, range_: str) -> str:
    return _url(spreadsheet_id, f"/values/{quote(range_, safe='')}")


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _require_sheet(meta: dict[str, Any]) -> None:
    if meta.get("mimeType") != drive.SHEET_MIME:
        raise ValueError(f"'{meta.get('name') or meta.get('id')}': {NOT_A_SHEET}")


def get_spreadsheet(spreadsheet_id: str) -> dict[str, Any]:
    """Title, link, created_by_app, and each tab's ID, position, and grid size."""
    spreadsheet_id = require_text(spreadsheet_id, "spreadsheet_id")
    file = drive.get_file(spreadsheet_id)
    if file.get("mime_type") != drive.SHEET_MIME:
        raise ValueError(f"'{file.get('name') or spreadsheet_id}': {NOT_A_SHEET}")
    with _mapped():
        value = request("GET", _url(spreadsheet_id), params={"fields": SPREADSHEET_FIELDS})
    properties = _dict(value.get("properties"))
    tabs = []
    for sheet in value.get("sheets") or []:
        props = _dict(_dict(sheet).get("properties"))
        if not props:
            continue
        grid = _dict(props.get("gridProperties"))
        kind = props.get("sheetType")
        tabs.append(
            compact(
                {
                    "title": props.get("title"),
                    "sheet_id": props.get("sheetId"),
                    "index": props.get("index"),
                    "rows": grid.get("rowCount"),
                    "columns": grid.get("columnCount"),
                    "type": kind if kind and kind != "GRID" else None,
                }
            )
        )
    return compact(
        {
            "id": value.get("spreadsheetId") or spreadsheet_id,
            "title": properties.get("title"),
            "web_link": value.get("spreadsheetUrl") or file.get("web_link"),
            "created_by_app": bool(file.get("created_by_app")),
            "time_zone": properties.get("timeZone"),
            "locale": properties.get("locale"),
            "sheets": tabs,
        }
    )


def _capped(rows: list[list[Any]], limit: int) -> tuple[list[list[Any]], bool]:
    """Keep whole rows until `limit` cells; a single row over the limit is cut."""
    kept: list[list[Any]] = []
    count = 0
    for row in rows:
        if count + len(row) > limit:
            if not kept:
                kept.append(row[:limit])
            return kept, True
        kept.append(row)
        count += len(row)
    return kept, False


def read_range(spreadsheet_id: str, range_: str, render: str | None = None) -> dict[str, Any]:
    """Return the cells of an A1 range as a list of rows, as shown (`value`), as typed (`formula`), or raw."""
    spreadsheet_id = require_text(spreadsheet_id, "spreadsheet_id")
    a1 = a1_range(range_)
    mode = render or "value"
    if mode not in RENDER:
        raise ValueError(f"render must be one of: {', '.join(RENDER)}")
    try:
        with _mapped():
            value = request(
                "GET",
                _values_url(spreadsheet_id, a1),
                params={"valueRenderOption": RENDER[mode], "majorDimension": "ROWS"},
            )
    except GoogleAPIError as exc:
        if exc.status == 400 and "invalid argument" in exc.detail.lower():
            _require_sheet(drive._metadata(spreadsheet_id))  # Google's 400 for a non-Sheet file says only this
        raise
    raw = value.get("values")
    rows = [row for row in raw if isinstance(row, list)] if isinstance(raw, list) else []
    kept, truncated = _capped(rows, MAX_CELLS)
    result: dict[str, Any] = {"range": value.get("range") or a1, "render": mode, "values": kept}
    if truncated:
        result.update(
            truncated=True,
            returned_rows=len(kept),
            total_rows=len(rows),
            note=f"Cut at {MAX_CELLS} cells; read the rest with a narrower range.",
        )
    return result


def _column_number(letters: str) -> int:
    number = 0
    for char in letters.upper():
        number = number * 26 + ord(char) - ord("A") + 1
    return number


def _split(a1: str, titles: list[str]) -> tuple[str | None, str]:
    """Split a normalized A1 range into (tab title or None for the first tab, cells)."""
    sheet, bang, cells = a1.rpartition("!")
    if bang:
        return sheet[1:-1].replace("''", "'") if sheet.startswith("'") else sheet, cells
    return (a1, "") if a1 in titles else (None, a1)


def _start(cells: str) -> tuple[int, int]:
    """Return the (row, column) of a range's top-left cell, 1-based; a missing part means 1."""
    match = START_CELL.match(cells.split(":", 1)[0])
    letters, digits = (match.group(1), match.group(2)) if match else ("", "")
    return int(digits) if digits else 1, _column_number(letters) if letters else 1


def _grow_grid(spreadsheet_id: str, a1: str, rows: list[list[Any]]) -> None:
    """Add rows and columns to the target tab when the values reach past its grid.

    `values.update` does not extend a tab: Google refuses a range past the grid ("exceeds grid limits").
    """
    with _mapped(write=True):
        value = request("GET", _url(spreadsheet_id), params={"fields": GRID_FIELDS})
    tabs = [_dict(_dict(sheet).get("properties")) for sheet in value.get("sheets") or []]
    tabs = [tab for tab in tabs if tab]
    title, cells = _split(a1, [str(tab.get("title")) for tab in tabs])
    tab = next((t for t in tabs if t.get("title") == title), None) if title is not None else (tabs or [None])[0]
    if tab is None:
        return  # an unknown tab: let the write report Google's own error
    grid = _dict(tab.get("gridProperties"))
    start_row, start_column = _start(cells)
    requests = []
    for dimension, needed, have in (
        ("ROWS", start_row + len(rows) - 1, grid.get("rowCount")),
        ("COLUMNS", start_column + max(len(row) for row in rows) - 1, grid.get("columnCount")),
    ):
        if isinstance(have, int) and needed > have:
            append = {"sheetId": tab.get("sheetId"), "dimension": dimension, "length": needed - have}
            requests.append({"appendDimension": append})
    if requests:
        with _mapped(write=True):
            request("POST", _url(spreadsheet_id, ":batchUpdate"), json_body={"requests": requests})


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, str | bool | int | float):
        return value
    raise ValueError("values cells must be strings, numbers, booleans, or null")


def write_range(spreadsheet_id: str, range_: str, values: list[list[Any]]) -> dict[str, Any]:
    """Write rows into an app-created spreadsheet as if typed (formulas, dates); return what was updated."""
    spreadsheet_id = require_text(spreadsheet_id, "spreadsheet_id")
    a1 = a1_range(range_)
    if not isinstance(values, list) or not values or not all(isinstance(row, list) for row in values):
        raise ValueError("values must be a non-empty list of rows (lists of cells)")
    rows = [[_cell(cell) for cell in row] for row in values]
    _require_sheet(drive.require_app_file(spreadsheet_id))
    _grow_grid(spreadsheet_id, a1, rows)
    with _mapped(write=True):
        value = request(
            "PUT",
            _values_url(spreadsheet_id, a1),
            params={"valueInputOption": "USER_ENTERED"},
            json_body={"majorDimension": "ROWS", "values": rows},
        )
    return compact(
        {
            "updated_range": value.get("updatedRange"),
            "updated_rows": value.get("updatedRows"),
            "updated_columns": value.get("updatedColumns"),
            "updated_cells": value.get("updatedCells", 0),
        }
    )
