Status: done 2026-11-30. Shipped in 0.9.0; live checks recorded in DESIGN.md.

# Google MCP — Create Folder Plan

## Goal

Let an agent create a Drive folder inside a folder the user can write to, so a batch of uploads
(photos from a listing, a set of scans) can go into its own folder without the user making it
by hand. `drive.file` already allows creating files and folders, and `upload_file` into user
folders is verified, so no new OAuth scopes.

## Behavior

- New tool `create_folder`: `name`, `parent_id?`. Returns the normalized file object of the
  folder plus `existed` (bool).
- `parent_id` defaults to the app-created `Agent uploads (don't edit)` folder, like
  `upload_file`'s `folder_id`. Otherwise it must be a folder the user can write to: read its
  metadata first and refuse, before any write, when it is not a folder
  (`mimeType != application/vnd.google-apps.folder`), is trashed, or is a shortcut (the error
  names `shortcut_target_id` so the agent can retry with the target).
- Find or create: if the parent already holds a non-trashed folder with exactly that name, return
  it with `existed: true` and create nothing (the first match if several). This keeps a retried
  call from leaving duplicate folders. Otherwise create it with
  `appProperties: {"google_mcp": "created"}` and return it with `existed: false`. A match the
  user made comes back with `created_by_app: false`; uploading into it still works.
- `name`: required, trimmed, non-empty, at most 255 characters, no control characters. `/` is
  allowed (Drive allows it); it does not create nested folders. Nested paths take one call per
  level.
- Name matching in the query escapes `\` and `'`.
- An app-created folder can be renamed with `update_file(name=…)`; no new code, but cover it in
  a live check.
- Not in this version: moving files or folders into it, deleting, nested-path creation, shared
  drives.

## Changes

1. `DESIGN.md` first: `create_folder` row in the Drive tools table; the find-or-create and
   parent rules above; a line in the write boundary saying the app can create folders where the
   user can write, and still never modifies what it did not create. Add the request to the
   Drive API table (`POST /files` with the folder MIME type, `parents=[parent_id]`,
   `appProperties`, explicit `fields`).
2. `drive.py`: `create_folder(name, parent_id=None)`, reusing `_metadata`, `_file`,
   `FOLDER_MIME`, `_default_folder`, and `_mapped(write=True)`. Keep `_app_folder` as it is.
3. `server.py`: register the tool. Its description says it finds an existing folder of the same
   name before creating one.
4. `instructions.md`: to put a batch of uploads in their own folder, `create_folder` under the
   target folder, then `upload_file` with its `id`; the tool never moves or renames user files.
5. `README.md` tool list, `CHANGELOG.md`, version 0.9.0 in `pyproject.toml`.
6. Offline tests (new `tests/test_drive_folders.py`, mocking `request`): creates with the
   marker and the right parent; returns the existing folder with `existed: true` and makes no
   POST; default parent is the Agent uploads folder; refuses a non-folder, a trashed folder and
   a shortcut parent before any POST; rejects empty, over-long and control-character names;
   escapes `'` and `\` in the search query.
7. `make lint`, `make test`, then `make install`.
8. Skills elsewhere in the monorepo that say the MCP cannot make folders (the
   `personal-documents` guide) get updated in the same change.
9. After the live checks pass, `make publish` to mirror to the public repo, archive this plan
   with a status line.

## Done when

Live, with the personal account:

- `create_folder` inside a user-made folder creates a folder marked `created_by_app`, and
  `upload_file` into it works.
- Calling it again with the same name returns the same ID with `existed: true`.
- With a user-made folder of that name already present, it returns that folder
  (`created_by_app: false`) and creates nothing.
- A file ID as `parent_id` is refused with no folder created.
- `update_file(name=…)` renames the app-created folder.
- These checks are added to "Verified behavior" in `DESIGN.md`.
