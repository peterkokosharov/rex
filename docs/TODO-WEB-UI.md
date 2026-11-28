# TODO: a browser UI for rex (rex-web) and an embeddable widget

Status: task description only, no work done yet. Owner priority: **low**. If someone funds the tokens, we build it.

How to use this file: clone the repo, give this file to an AI coding agent with the words "do phase P1", review the
result, commit and push. One pull request per phase, in order.

## Goal

1. `rex-web` (codename Lassie in the architecture docs): a browser UI on top of rex, served from the one install
   folder. Plan and wire contract: `docs/design/2026-11-28-rex-architecture.md` (the `ai_runtime_rex.web` package,
   transport 3 "HTTP + SSE + WebSocket", and `lib_runtime_rex`). Read it first and follow it; if this file and the
   design disagree, the design wins and this file gets fixed.
2. Second shape: an embeddable chat widget (panel) that a dev tool or internal portal includes through an iframe or
   a small script tag.

## Quick option without code (evaluation only)

Open WebUI or LibreChat can be pointed at kiko's OpenAI endpoint `http://127.0.0.1:4000/v1` **(to verify: settings
names, auth field, current versions)**. Both are heavy (Docker, many dependencies) **(to verify)**, so they are not
our product. Use them only as a reference for the features users expect (history, model picker, markdown, stop
button). They speak plain chat-completions: no rex tools, no permission prompts, no workspace.

## Design constraints

- Server: Python standard library only (`http.server` / `wsgiref` level, or the kikolib router already vendored).
  No web framework, no ASGI server.
- Client: plain JavaScript + CSS, files served as they are. No Node, no npm, no build step, no bundler.
- Runs from the one install folder; no database server. State is files (the existing `SessionStore`).
- Uses `lib_runtime_rex` **in-process** (one `Agent` per session, own `workspace`); no shell process per chat.
- Streaming with SSE (events as in the design, section 4.1). WebSocket only if the design asks for it.
- Tool permission prompts appear in the browser; deny-first, same rules and same `Asker` protocol as the TUI.
- Workspace confinement and the allow buffer are reused from the library, not re-implemented.
- Auth: random local token by default (header or cookie); optional login for shared hosts.
- Binds `127.0.0.1` by default; any other `--host` needs an explicit flag and a token file.

## Features, phased

**P1 chat core.** Chat page, streamed answer, tool-call cards (collapsible: name, arguments, result), permission
dialog (allow once / allow for session / deny), stop button, token handling.
Done when:
- [ ] a prompt streams token by token;
- [ ] a write tool call pops the dialog and nothing is written before "allow";
- [ ] deny and browser close both end the call cleanly;
- [ ] the client is static files only (no build step).

**P2 sessions and models.** Session list and reopen (history), new/rename/delete session, model and backend picker
read from `rex.config`, kiko status (up/down, models served).
Done when:
- [ ] a reopened session shows the old messages and continues;
- [ ] the picker lists exactly the configured models;
- [ ] kiko down shows a clear message, not a stack trace.

**P3 files and settings.** Workspace file browser (read-only first), diff view for edits the agent proposes,
settings pages mirroring what the TUI panels do (see `docs/TODO-IDE-PANELS.md` for the panel idea, not its scope).
Done when:
- [ ] browsing cannot leave the workspace;
- [ ] a proposed edit shows as a diff before approval;
- [ ] a settings change is written through the same code path as the TUI.

**P4 widget mode.** `/embed` page for an iframe, plus a small script (`rex-widget.js`) that adds a chat panel to a
host page. CSP `frame-ancestors` and an origin allow-list in `rex.config`; per-embed token; the host page cannot
read the conversation.
Done when:
- [ ] a demo host page on another origin embeds the panel;
- [ ] an origin not on the list is refused;
- [ ] no secret is visible in the host page source.

## Reuse in Zmey IDE

The owner's longer plan is our own IDE, "Zmey" (py-vision TUI + Qt; language packs Python then Java; DAP/LSP;
terminal panel; ai-rex embedded in-process through `lib_runtime_rex`, seeing the open file, selection and failing
test, with edits shown as a diff to accept). No Zmey doc exists in this repo yet, so this section is the pointer.

So build these parts as reusable pieces behind **one engine API**, not as web-only code, and let the rex TUI,
rex-web / widget and Zmey share them:

- chat transcript with collapsible tool calls;
- deny-first permission dialog;
- backend/model picker read from `rex.config`;
- kiko status and control;
- sessions (list, reopen);
- diff view for proposed edits.

The TUI side already exists in py-vision (`TranscriptView`, `ask_from_thread`, `build_permission_box`) **(to verify:
current names and paths)**; reuse its behaviour, do not fork the rules. Keep the web parts UI-agnostic at the API
level: the same event stream everywhere (`token`, `tool_call`, `tool_result`, `permission_request`, `end`), and the
decision flowing back through the same `Asker` path. Web code only renders events and sends decisions.

## Tests

- Server: stdlib `unittest`, real server on an ephemeral port in a thread, fake LLM (no network, no kiko needed).
  Cover each route, SSE framing, permission round trip, stop, auth failures, path traversal attempts.
- Browser smoke (Selenium or a headless browser) is **optional and dev-only**: never a runtime dependency, skipped
  when not installed.
- Follow `TESTING.md`; every code change needs tests.

## Security checklist (every phase)

- [ ] CSRF: state-changing calls need the token header; no cookie-only auth; check `Origin`.
- [ ] CSP set on every page; no inline scripts; no `eval`.
- [ ] XSS: rendered markdown is escaped or sanitised (model output is untrusted); links get `rel=noopener`.
- [ ] Path traversal: file routes resolve inside the workspace only (symlinks too).
- [ ] The token never appears in a URL, log line or referrer. The design mentions `?t=`; at most use it for the
      first launch link and swap it for a cookie at once, or drop it.
- [ ] Loopback bind by default; DNS-rebinding guard (check `Host`).
- [ ] No keys in the repo or in responses; placeholders such as `sk-REPLACE-ME` in docs.

## Rules for contributors

- Production code: Python standard library only. No new runtime dependencies. Dev tools may be used for tests.
- Readable code: small functions, plain names, comments where the reason is not obvious; JS without frameworks.
- One pull request per phase; do not mix phases.
- Follow `AGENTS.md`, `docs/CODE-STANDARDS.md` and `TESTING.md`.
- Never commit keys, tokens or machine-specific paths.
