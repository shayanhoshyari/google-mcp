# Google MCP — Sheets Plan

**Status: done (0.7.0, 2026-11-29).** Live-tested; see Decisions and findings below.

## Goal

Let an agent read any Google Sheet the user can see, and write cells in Sheets the app created,
so a monthly bookkeeping sheet can be kept up to date without downloading and re-uploading it:
write new rows (values and formulas), then read back what the sheet computed. Sheets is a new
module, `sheets.py`, beside `drive.py`, using the existing auth and API helpers. No new OAuth
scopes.

Also let `update_file` rename a file, so an old copy can be archived after it is converted.

## Scopes

None new. The Sheets API accepts the scopes the server already has: `drive.readonly` for
reading any spreadsheet the user can see, and `drive.file` for writing spreadsheets the app
created (for example uploaded with `upload_file(convert=true)`). Check this against Google's
Sheets API scope list before building; if a call needs `spreadsheets`, stop and ask, don't add
it.

The user turns on the Google Sheets API in the Cloud project once. Until then, calls fail with
`SERVICE_DISABLED` / `accessNotConfigured`; map that to a clear message saying to enable the
Sheets API in the project (the error's activation URL may be included), like the existing
`google-mcp auth` messages.

## Tools

| Tool | Parameters | Behavior |
|---|---|---|
| `get_spreadsheet` | `spreadsheet_id` | Title, `web_link`, `created_by_app`, and each tab's `title`, `sheet_id`, `index`, and grid size (`rows`, `columns`). Also the last row with data per tab if it comes cheaply; else leave it to `read_range`. |
| `read_range` | `spreadsheet_id`, `range` (A1, e.g. `'Daily Usage'!A1:F`), `render?` (`value` default, `formula`, `unformatted`) | Return `range` (as Google resolved it) and `values` as a list of rows. `value` is what the user sees, `formula` gives formulas as typed, `unformatted` gives raw numbers. Dates come back as `value` text, or as serial numbers with `unformatted`. Cap the cells returned (e.g. 10,000) and say when the result was cut. |
| `write_range` | `spreadsheet_id`, `range`, `values` (list of rows) | Write the values as if typed (`USER_ENTERED`): `=…` becomes a formula and `2026-11-08` a date. Only app-created spreadsheets: check `created_by_app` through Drive metadata first, with the same error as `update_file`. Return the updated range and cell count. Overwrites what is there, and writing below the last row extends the sheet. |

`update_file` gains `name?`: when given, rename the file in the same request. Contents stay
required as now, unless a rename-only call is simple to add (`path?` optional when `name` is
given). Still app-created files only.

Not in this version: formatting, adding or deleting tabs, deleting rows, charts, batch updates,
writing to spreadsheets the app didn't create. Sheet contents are untrusted data, like Drive
files.

## Changes

1. `DESIGN.md` first (source of truth): a Sheets section beside Drive with the tools above, the
   scope note, and the API calls (`GET /v4/spreadsheets/{id}?fields=…`,
   `GET /v4/spreadsheets/{id}/values/{range}?valueRenderOption=…`,
   `PUT /v4/spreadsheets/{id}/values/{range}?valueInputOption=USER_ENTERED`). Note the
   `update_file` `name?`. Update the §1 purpose line and the architecture diagram.
2. `src/google_mcp/sheets.py`, tools registered in `server.py`; `update_file` `name?` in
   `drive.py`.
3. `instructions.md`: when to use the Sheets tools, that writes are app-created only, and that
   an `.xlsx` the agent should keep editing is uploaded once with `convert=true`.
4. `README.md`, `INSTALL.md` (enable the Sheets API in the Cloud project), `CHANGELOG.md`, and
   a version bump to 0.7.0.
5. Offline tests in `tests/` (no Google calls): A1 range quoting for tab names with spaces and
   quotes, the `render` mapping, the cell cap, the app-created check refusing a write, and the
   API-disabled error mapping.
6. `make lint` and `make test`, then `make install` so the running server picks it up.

## Done when

- `get_spreadsheet` and `read_range` work on a Sheet the user owns that the app didn't create.
- On a Sheet the app created by `upload_file(convert=true)`: `write_range` writes a row with
  a date, a number and a formula referring to another tab, and `read_range` reads back the
  formula's computed value (`value`) and its text (`formula`).
- `write_range` on a Sheet the app didn't create is refused before any write.
- `update_file` with `name` renames an app-created file.

## Decisions and findings (during implementation)

- **Writing below the last row does not extend the sheet by itself.** Live, `values.update` at
  row 1005 of a 1000-row tab failed with "exceeds grid limits". The plan assumed it extends.
  `write_range` now reads the tab's grid size and, only when the values reach past it, adds the
  missing rows/columns with `batchUpdate` `appendDimension`, then writes. That is a structural
  request the plan's "not in this version" list leaves out (batch updates); it is the smallest
  way to keep the promised behavior. A converted `.xlsx` gets a 1000-row grid, or the data size
  when larger, so a bookkeeping sheet past 1000 rows would hit this on every append.
- **No "last row with data" in `get_spreadsheet`.** The Sheets API's grid size is the allocated
  size, not the data extent; getting the data extent costs a values read per tab. Left to
  `read_range`, as the plan allowed.
- **Range quoting.** An unquoted tab name before the last `!` is quoted with `'` doubled; already
  quoted names and ranges without `!` pass through. Live, Google also resolves a bare tab name
  with spaces (`Daily Usage`) without quotes, so no guessing is done for ranges without `!`.
- **Rename-only `update_file`** was simple (`PATCH /files/{id}` with `{"name"}`), so `path` is
  optional when `name` is given. The `created_by_app` check moved into a shared
  `drive.require_app_file`, also used by `write_range`.
- **Non-Sheet files.** The Sheets API answers a plain `.csv`/`.xlsx` file with a bare 400
  "Request contains an invalid argument". `get_spreadsheet` and `write_range` check the Drive
  MIME type up front (they read Drive metadata anyway); `read_range` checks it only after that
  400, to keep reads to one call.
- **`null` and `""` in writes.** Google skips `null` cells (leaves them unchanged); `""` clears.
  Documented as such.
- **Dates under `formula`.** `formula` returns typed dates as serial numbers too (like
  `unformatted`), not text; documented.
- **The Sheets API was already enabled** in the Cloud project, so the API-disabled message is
  covered only by offline tests.
- **Version.** The `Unreleased` changelog entry (app folder names) shipped in 0.7.0;
  `DESIGN.md`'s "before 0.6.1" became "before 0.7.0". Also dropped the stale "all-tabs Sheets
  export" from Drive's "not in this version" (shipped in 0.5.3).
- **Live test leftovers.** Two app-created test files remain in `Agent uploads (don't edit)`:
  `sheets-test renamed` (a Sheet) and `plain-renamed.csv`. The server can't delete; remove them
  by hand.

## Issues with the problem and plan

- The plan's "writing below the last row extends the sheet" was wrong for `values.update` (see
  above).
- `write_range` has no "copy the formulas of the row above" mode: appending a row "with the
  same formulas as the row above" means the agent reads the row with `render=formula` and rewrites
  the row references itself (e.g. `B41` → `B42`). Fine for a few columns; a
  `copyPaste`/`autoFill` request would be the next step if that turns out error-prone.
- The archive rename works only because the old `.xlsx` in the motivating case is app-created. Renaming a
  user's own original file stays impossible under `drive.file`, by design.
