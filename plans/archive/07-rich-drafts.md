# Google MCP — Rich Drafts Plan

Status: done in 0.8.0 (2026-11-29).

## Goal

Let an agent write drafts that go beyond plain text (bold, italic, named links, lists, headings)
by giving the body in Markdown. Nothing else changes: the server never sends, the user reviews
and sends from Gmail, and `gmail.compose` already covers it, so no new OAuth scopes.

## Behavior

- `create_draft` and `update_draft` gain `body_format?`: `text` (default, as today) or
  `markdown`. In `update_draft`, `body_format` goes with a supplied `body`; passing it without
  `body` is an error.
- A Markdown draft is `multipart/alternative`: a `text/plain` part holding the Markdown source
  as written, and a `text/html` part rendered from it. With attachments, that sits inside the
  existing `multipart/mixed`.
- Because the plain-text part is the source, `read_draft` returns the Markdown the agent wrote.
  `read_draft` and `read_email` are otherwise unchanged.
- Markdown supported: paragraphs, bold, italic, links, bullet and numbered lists, inline code,
  headings. A single newline is a line break (emails rely on this for sign-offs and addresses).
  Raw HTML in the Markdown is shown as text, not passed through. Bare URLs are not turned into
  links; write `[label](url)`. The HTML has no styles, so Gmail's own look applies.
- `update_draft` still rewrites the whole message. Formatting is kept only when the update
  supplies a Markdown body; any other update (subject, recipients, attachments only, or a
  plain-text body) saves a plain-text draft, as today. Formatting the user added in Gmail is
  lost either way.

## Changes

1. `DESIGN.md` first: `body_format` in the Gmail tools table; the Markdown subset; the MIME
   layout; the `update_draft` rule above. Drop "HTML bodies" from "Not in this version" and fix the "plain-text body" wording in the Updates paragraph.
2. `gmail.py`: render with `markdown-it-py`'s default preset (raw HTML off) plus
   `breaks: True`. Build the message with `set_content(source)`, then
   `add_alternative(html, subtype="html")`, then attachments. The 25 MB check counts both
   parts. Add the dependency to `pyproject.toml` and run `make dev`.
3. `instructions.md`: use `body_format: "markdown"` when formatting or named links help; pass
   the full Markdown body again on updates to keep formatting.
4. `README.md` tool list, `CHANGELOG.md`, version 0.8.0.
5. Offline tests: MIME layout with and without attachments; plain-text part equals the source;
   `read_draft` returns the source; single newline becomes `<br>`; raw HTML escaped;
   `update_draft` with a Markdown body, and without one (plain text); `body_format` without
   `body` rejected; default stays plain text.
6. `make lint`, `make test`, then `make install`.
7. After the live checks pass, `make publish` to mirror to the public repo.

## Done when

- In Gmail, a Markdown draft shows bold, a named link, a list, and a sign-off on separate lines,
  with and without an attachment, and as a reply in its thread.
- `update_draft` with a new Markdown body keeps the formatting; a subject-only update leaves a
  plain-text draft.
- Drafts without `body_format` are plain text exactly as before.
- These live checks are added to the verification list in `DESIGN.md`.
