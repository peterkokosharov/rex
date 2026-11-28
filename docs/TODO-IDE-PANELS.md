# TODO: use rex / kiko from IDE side panels

Status: task description only, no work done yet. Owner priority: **low, nice-to-have**.

How to use this file: clone the repo, give this file to an AI coding agent (Claude Code or rex) with the words
"do this", review the result, commit and push. Do the two paths as two separate pull requests.

## Goal

Today rex is used from the terminal. We want to use it (or at least the models behind it) from the chat/agent side
panel of an IDE: VS Code, Zed, IntelliJ/PyCharm, and optionally Neovim/Emacs.

Facts below about third-party extensions are from memory as of 2026 and are marked **(to verify)**. Check each one
against the current version before writing it into the docs. Do not copy unverified claims.

## Path A: VS Code agent extensions on the kiko endpoint (no code in rex)

Several VS Code extensions accept any OpenAI-compatible endpoint: Cline, Roo Code, Continue **(to verify)**.
Point them at kiko, `http://127.0.0.1:4000/v1` (or at LiteLLM, same shape). rex itself is not involved.

Tasks:

1. Install each extension at its current version and connect it to a running kiko/LiteLLM.
2. Write `docs/IDE-VSCODE.md` with, per extension:
   - exact settings (provider choice, base URL, model name, any "custom headers" or "OpenAI compatible" switch);
   - the auth note: kiko may run with a master key. Say which field takes it (for example an "API key" field)
     **(to verify)**. Never commit keys; use placeholders such as `sk-REPLACE-ME` in all examples;
   - a tool-use smoke test with several steps: ask the agent to create a file, run a command, read the output,
     then fix an intentional error. Record what the agent should do and what a pass looks like;
   - known limits seen while testing (models without tool calling, streaming quirks, context size, cost display).
3. Mark every fact you could not confirm as "to verify" in the doc, with the date and version you tested.

Done when:

- [ ] `docs/IDE-VSCODE.md` exists and covers at least two of the three extensions end to end.
- [ ] Each covered extension passed the multi-step smoke test against a real kiko, or the failure is documented.
- [ ] No key, token or personal URL appears in the repo (grep before commit).
- [ ] The doc states the tested extension versions and the date.

## Path B: rex as the agent through ACP

ACP (Agent Client Protocol, started by Zed) lets an editor run an agent as a child process and talk JSON-RPC over
stdin/stdout. Clients **(to verify)**: Zed (native), JetBrains AI Assistant (custom agent: command + args + env +
working directory), VS Code through community ACP extensions, Neovim and Emacs plugins.

ai-rex already has an ACP bridge: `ai-rex acp` / `python -m runtime --acp`, see `runtime/__main__.py` and
`runtimelib/acp` (and [PROTOCOLS.md](PROTOCOLS.md), "Agent Client Protocol"). On old master it was the `ai-rex-acp` wrapper.
Check which code is current on this branch before you start.

Tasks:

1. Test `--acp` against the **current** ACP spec (https://agentclientprotocol.com) with a scripted fake client
   written in Python stdlib. Cover: `initialize`, `session/new`, `session/prompt`, streaming `session/update`
   notifications, a tool permission request (`session/request_permission`), and `session/cancel`.
   Put it under `tests/` so it runs with the normal test suite. Fix bridge bugs you find.
2. Make ACP read `rex.config` (`--config`, `AI_REX_CONFIG`, or the install folder) so the IDE needs no environment
   variables. Today the README example passes `AI_REX_LITELLM__*` through `env`; after this change an IDE entry
   should need only `command` and `args`. Keep the old env variables working.
3. Write `docs/IDE-ACP.md`: step-by-step setup for Zed and IntelliJ, each on Windows and Linux, with the exact
   config snippets, the expected behaviour (what you see in the panel, how tools and permissions look), and a
   troubleshooting section. Include this note: running `ai-rex --acp` by hand just waits for JSON-RPC on stdin.
   That is normal, not a hang. Mention that stdout must stay JSON-RPC only; logs go to stderr.
4. If you can, try one more client (VS Code ACP extension or Neovim) and add a short section. Otherwise list it as
   untested.

Done when:

- [ ] The fake-client test passes in CI/locally and covers the six items above.
- [ ] `ai-rex acp` works with only `command` + `args` when `rex.config` is found.
- [ ] `docs/IDE-ACP.md` exists with Zed and IntelliJ steps for Windows and Linux, plus troubleshooting.
- [ ] Verified by hand in at least one real client; note which client and version.
- [ ] README ACP section updated if the config example changed.

## Rules for contributors

- Production code: Python standard library only. No new runtime dependencies. Tests may use dev tools.
- Tests are required for every code change (Path B). Path A is documentation; its "test" is the smoke run.
- Keep the code readable: small functions, plain names, comments where the reason is not obvious.
- One pull request per path. Do not mix them.
- Never commit keys, tokens, or machine-specific paths. Use placeholders.
- Follow `AGENTS.md`, `docs/CODE-STANDARDS.md` and `TESTING.md`. There is no CONTRIBUTING file at the moment; if one
  is added later, follow it too.
