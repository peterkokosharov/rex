# Wire contract transcripts

What this folder is: recordings of what `python -m runtime --jsonl` (JSONL protocol v1, `docs/PROTOCOLS.md`) and
`python -m runtime --acp` (editors, JSON-RPC) put on the wire, plus a test that replays them. Front-ends (web page,
both TUIs) and editors depend on this exact wire, so a code move must not change it.

## Files

- `transcripts/*.jsonl` - one recording each. Line 1 is a header (command line, the mock model's script, a note).
  Then `{"in": ...}` (client to engine), `{"out": ...}` (engine to client), `{"close": true}` (client closes stdin),
  `{"exit": N}`. Values that change per run are placeholders: `<CWD>`, `<HOME>`, `sess_<1>`, `msg_<1>`, `call_<1>`,
  `<TIME>`, `<VERSION>`, `<SHELL>`; timings and token, context and usage counts (`used`, `percent`, `turn`, `session`) are zeroed: they are NOT pinned.
  The last row `{"llm_requests": [...]}` pins what the engine sent to the model, per request: model name, names of
  the tools offered and the sequence of message roles (not their text). `{"in_raw": "..."}` is a line sent as it is
  (bad JSON). Never edit these files by hand.
- `test_contract_replay.py` - starts the real engine as a child process against a scripted mock model
  (`contract_mock_llm.py`, localhost, no network), sends every `in`, and compares the next `out` lines with the
  recording. Any difference fails the test and shows the recorded and the actual message.
- `contract_scenarios.py` - the scripted conversations the recordings come from (what to send, where to wait).
- `contract_wire.py` - shared code: engine launcher, normaliser, `record()` and `replay()`.
- `record.py` - the recorder.

## Transcripts and what they pin

JSONL: `jsonl_chat_tool_allow` (ready, prompt, bash call, permission ask, allow_once, final, usage, context, bye),
`jsonl_permission_deny`, `jsonl_reset_and_model` (reset, bad line, model and command-model switch, second chat),
`jsonl_errors` (bad JSON line, JSON that is not an object, unknown type, empty chat, unknown command, empty model),
`jsonl_stop` (stop during a streaming answer), `jsonl_session_start` / `jsonl_session_resume` /
`jsonl_session_continue` (`--session ID`, `--continue`, `history`, `sessions`; resume replays start first in the same
folder). ACP: `acp_prompt_tool_permission` (initialize, session/new, prompt with a tool call whose permission
question is denied by the server, close, shutdown), `acp_cancel` (session/cancel gives stopReason cancelled),
`acp_errors` (unknown method, unknown session, empty prompt, ping).
Today's ACP never sends `session/request_permission` and has no `session/load`; the recordings pin exactly that.

## Run

    .venv-test/Scripts/python -m pytest tests/contract -q        (Linux/macOS: .venv-test/bin/python)

Expected: all pass (about 20 seconds). If one fails: read the "recorded / got" lines. Do not re-record to make it
green. First find out which change altered the wire.

## Re-recording (rules)

Allowed only when the wire is changed ON PURPOSE: a new protocol field, a new protocol number, the planned ACP
permission mapping (layering spec step 9). Not allowed to fix a failing refactor step (steps 4-12 must replay
byte-identical). Procedure: change the code, run `python tests/contract/record.py [name ...]` (no name = all;
needs only the checkout, no network), look at `git diff tests/contract/transcripts`, and say in the commit message
which lines changed and why. Additions only for JSONL v1 (`docs/PROTOCOLS.md` stability rule).

The recorder writes the same bytes on every run (check: record twice, `git diff` is empty). Recordings carry no
folders, user names, ports, keys or timestamps; `test_transcripts_hold_no_machine_specifics` checks that.
