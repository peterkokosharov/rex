<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5, claude-opus-5-5
Licensed under MIT License
-->

# Connecting ai-rex to a model

`ai-rex` has no model of its own and does not bundle a gateway. It connects to an endpoint that **you** run or
subscribe to. Decision 2026-11-28: kiko is **not** embedded in ai-rex; it is one possible backend among others.

Three ways, from least to most direct:

1. [kiko gateway](#1-kiko-gateway) (separate install), including the Claude CLI gateway (`cgw`).
2. [LiteLLM proxy](#2-litellm-proxy), any provider behind it.
3. [Direct provider endpoints](#3-direct-provider-endpoints) (OpenAI, Anthropic native, Gemini through its OpenAI-compatible endpoint, others).

## The settings that matter

Order of precedence everywhere: flag > environment variable > `rex.config` > default (the file: see
[Using rex.config](#using-rexconfig)). Full flag table: [AI-REX.md](AI-REX.md).

| What | Flag | Environment variable | Default |
|---|---|---|---|
| Endpoint URL | `--base-url URL` (wins over `--port`) | `AI_REX_BASE_URL` (older name `LITELLM_BASE_URL`) | `http://127.0.0.1:4000` |
| Local port only | `-p`, `--port N` | `AI_REX_PORT` | `4000` |
| Model name | `-m`, `--model NAME` | `AI_REX_MODEL` | `sonnet` |
| Wire format | `--provider auto\|openai\|anthropic\|gemini` | `AI_REX_PROVIDER` | `auto` |
| API key | `--api-key-env NAME` (names the variable; a key value is never a flag) | `AI_REX_API_KEY`, else `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `GOOGLE_API_KEY`, else `LITELLM_API_KEY` | none |
| Timeout per model step | `--timeout S` | `AI_REX_TIMEOUT` | `600` |

Facts to know:

- `auto` picks the wire format from the URL host: `anthropic.com` gives `anthropic`, everything else gives `openai`
  (also `googleapis.com`: there is no native Gemini wire any more). `--provider gemini` is a shortcut, see the Gemini
  section below.
- **Base URL rule (OpenAI wire format).** A base URL **without a path** gets `/v1`: `http://host:4000` requests
  `http://host:4000/v1/chat/completions` and `/v1/models` (every existing local config). A base URL **with a path**
  is used as given plus `/chat/completions` (and `/models`): `http://host:4000/v1`,
  `https://openrouter.ai/api/v1`, `https://generativelanguage.googleapis.com/v1beta/openai/`, an Azure deployment
  path. A query string (`?api-version=...`) stays at the end of the request URL. Changed in step 5 of the
  2026-11-29 cleanup: before, a trailing `/v1` was stripped and `/v1/chat/completions` always appended, so a base
  URL such as `https://openrouter.ai/api` (no `/v1`) now needs its full path `https://openrouter.ai/api/v1`.
- The key is read from the environment only; ai-rex never prints or logs it. A `rex.config` backend with
  `api_key_env` gets **only** that variable: `AI_REX_API_KEY` is never sent to it (key isolation). For an OpenAI-compatible endpoint that
  needs no key (a local gateway) you set nothing.
- **Where the settings live.** Plain `ai-rex` (REPL and `-i` / `-f` one-shot) reads flags, environment variables
  and `rex.config` (in the install folder, or named by `--config` / `AI_REX_CONFIG`); see
  [Using rex.config](#using-rexconfig). Older installs' `<install>\ai-rex.json` held only the shell choice and is
  still read as a fallback for it.
- Make a choice permanent by setting the variables in your shell profile (Windows: `setx AI_REX_BASE_URL ...`, then
  open a new terminal; Git Bash: `export` in `~/.bashrc`).

Examples below use Git Bash / Linux / macOS syntax. On Windows `cmd` write `set VAR=value & ai-rex ...`.

## Verify it works (all three ways)

```bash
ai-rex -i "Reply with the single word OK" --no-tools
```

Expected: the model's answer on stdout (`OK`) and exit code 0. Failures are one line on stderr:

| Message | Meaning |
|---|---|
| `cannot connect to HOST:PORT: ConnectionRefusedError` | nothing listens there; start the backend or fix `--base-url` / `--port` |
| `provider anthropic needs an API key: set ANTHROPIC_API_KEY (or use --api-key-env NAME)` | exit code 2; a native provider needs a key |
| `environment variable NAME is not set` | `--api-key-env NAME` names an empty variable |

`--no-tools` keeps the check to the model alone. Without it the model also gets file and shell tools, and ai-rex
asks before it writes or runs anything. Add `-vv` to see the endpoint and model that are used. From a git
checkout use `./ai-rex` (or `ai-rex.cmd`) instead of `ai-rex`.

## 1. kiko gateway

kiko is a separate program (own repo, own installer). Once it runs, ai-rex treats it as any OpenAI-compatible
endpoint. Install and start kiko by its own documentation (`docs/INSTALL.md` in the kiko repo); this page starts
where `http://127.0.0.1:4000/health` answers `{"status":"ok"}`.

```bash
curl http://127.0.0.1:4000/health
curl http://127.0.0.1:4000/v1/models          # the model names you can pass to -m

# port 4000 and model sonnet are the defaults:
ai-rex -i "say OK" --no-tools
# another model or another place:
ai-rex -m haiku -i "say OK" --no-tools
ai-rex --base-url http://127.0.0.1:4001 -m haiku -i "say OK" --no-tools
```

A real multi-step run with tools (the model lists the folder, then reads files to compare them; `--non-interactive`
denies every write or shell command, reads are allowed, `-v` prints each tool call):

```bash
cd some-folder
ai-rex -v --non-interactive -m haiku -i "list the files in this folder and name the largest"
```

Tested on 2026-11-28: Windows 11, Python 3.14.7, kiko at `127.0.0.1:4000`, model `haiku`: passed, 5 tool calls
(`fileops` list, a `bash` call that was denied, then three `fileops` reads), answer `big.txt`, exit 0, 17 s.
The same one-shot without tools (`--no-tools`) also passed with `-m haiku`, via `--base-url` and via
`AI_REX_BASE_URL` + `AI_REX_MODEL`.

Use the model names kiko lists in `/v1/models` (its own aliases such as `sonnet`, `haiku`, `opus`), not the
upstream provider's names. A kiko on its default local setup needs no key. If your kiko was started with an access
key (for example a master key), pass it through the environment:

```bash
export AI_REX_API_KEY=...        # sent as "Authorization: Bearer ..."
```

### Claude subscription through kiko: the Claude CLI gateway (cgw)

With a Claude subscription and no API key you can use Claude as the model. The chain is:

```
ai-rex  ->  kiko (port 4000)  ->  claude_cli_gateway.py (port 4100)  ->  `claude -p`  ->  your subscription
```

`scripts/claude_cli_gateway.py` (in this repo, stdlib only) is a small OpenAI-compatible server. It answers
`/v1/models` and `/v1/chat/completions` by running the locally logged-in `claude` CLI. It binds to `127.0.0.1`,
needs the `claude` binary on `PATH` and a logged-in CLI, and emulates tool calls (ai-rex runs the tools itself,
never `claude`). Models: `haiku`, `sonnet`, `opus` or a full id such as `claude-sonnet-4-6`.

1. Start the gateway on a port kiko will use for it (token optional, from a file):

   ```bash
   python3 scripts/claude_cli_gateway.py --port 4100 --default-model haiku --token-file ~/.cgw-token
   ```

   Without a token any local process can use the gateway; with one, every request needs `Authorization: Bearer <token>`.
2. Register it in kiko as a provider named `cgw` and give the models (kiko repo, `docs/CLAUDE-CHAIN-WINDOWS.md`; run
   the commands from `kiko-src/gateway` with `PYTHONPATH=.`; the token is passed by the **name** of a variable):

   ```bash
   python3 -m kiko_lite add-provider cgw --api-base http://127.0.0.1:4100/v1 --api-key-env CGW_TOKEN
   python3 -m kiko_lite add-model sonnet --provider cgw/sonnet --api-base http://127.0.0.1:4100/v1 --api-key-env CGW_TOKEN --class SONNET
   ```

   Start kiko with `CGW_TOKEN` set to the token value if you used a token.
3. Use it from ai-rex exactly as in the section above: `ai-rex -m sonnet -i "say OK" --no-tools`.

Tested on 2026-11-28: Windows 11, Python 3.14.7. On the test machine kiko's own model list (`/v1/models`) has
`haiku`, `sonnet` and `opus` routed to the Claude CLI gateway (kiko's `docs/MODELS.md`: provider `custom/<id>`,
key name `CGW_TOKEN`), and the multi-step run above with `-m haiku` passed through that chain. The registration
commands in step 2 and the direct gateway start below were **not** re-run (kiko was not to be reconfigured).

Privacy note: if the installed `claude` CLI has no `--safe-mode`, your user-level `~/.claude/CLAUDE.md` and user
settings are sent with every request (the gateway prints a note at startup). Keep private notes out of that file
or use a CLI that has `--safe-mode`.

**Without kiko.** ai-rex can talk to the gateway directly; kiko is not required for this path:

```bash
python3 scripts/claude_cli_gateway.py --port 4000 --default-model haiku        # terminal 1
ai-rex -m haiku -i "say OK" --no-tools                                          # terminal 2
```

With a gateway token: `export AI_REX_API_KEY=<token>` in terminal 2.

## 2. LiteLLM proxy

LiteLLM is a separate Python tool (`pip install 'litellm[proxy]'`); it gives one OpenAI-compatible endpoint in front
of many providers. This repo has a starting file, `litellm_config.yaml.example`.

`config.yaml`:

```yaml
model_list:
  - model_name: gpt-4o                      # the name you pass to ai-rex -m
    litellm_params:
      model: openai/gpt-4o
      api_key: os.environ/OPENAI_API_KEY    # read from the environment, never written here
  - model_name: claude-sonnet
    litellm_params:
      model: anthropic/claude-sonnet-4-5
      api_key: os.environ/ANTHROPIC_API_KEY
general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY # REQUIRED by LiteLLM 1.111; clients must send it
```

Start it (the provider keys must be in the environment of this process):

```bash
export OPENAI_API_KEY=... ANTHROPIC_API_KEY=... LITELLM_MASTER_KEY=sk-choose-one
litellm --config config.yaml --host 127.0.0.1 --port 4010
```

Use a port other than 4000 if kiko runs there. On a Windows console with a non-UTF-8 code page (for example cp1251)
LiteLLM's start banner crashes with `UnicodeEncodeError`; set `PYTHONUTF8=1` before starting it.

Connect ai-rex (port 4000 is the default; on another host use `--base-url`):

```bash
export AI_REX_API_KEY=sk-choose-one            # the proxy's master key
ai-rex --base-url http://127.0.0.1:4010 -m gpt-4o -i "Reply with the single word OK" --no-tools
ai-rex --base-url http://litellm.example:4010 -m claude-sonnet -i "say OK" --no-tools
```

Without the master key LiteLLM answers `HTTP 400 ... No connected db` (ai-rex prints it as one error line).

Tested on 2026-11-28: Windows 11, Python 3.14.7, LiteLLM 1.111.0 in a throwaway venv, port 4010, with a config
whose single model (`haiku`) pointed at kiko's `http://127.0.0.1:4000/v1` (`model: openai/haiku`, `api_base`, and
`api_key: os.environ/UPSTREAM_KEY`; kiko ignores the key value). `curl /v1/models` with the master key listed
`haiku`; `AI_REX_API_KEY=<master key> ai-rex -v --non-interactive --base-url http://127.0.0.1:4010 -m haiku -i "list
the files in this folder and name the largest"` passed with tool calls (`fileops`, a denied `bash`, `fileops` reads).
Without the key it failed as described above. LiteLLM was stopped afterwards.

The model name is the `model_name` from `config.yaml`. kiko can generate such a file from its own model list
(`GET /kiko/v1/export?format=litellm` in kiko versions that have it; see `docs/API-CONTRACT.md` in the kiko repo).

## 3. Direct provider endpoints

No proxy in between. The key comes from the provider's own environment variable; the key itself never goes on the
command line.

### OpenAI

```bash
export OPENAI_API_KEY=...
ai-rex --base-url https://api.openai.com -m gpt-4o-mini -i "say OK" --no-tools
```

Base URL `https://api.openai.com` (ai-rex adds `/v1/chat/completions`). Tested: **not run (no key)**.

### OpenRouter

```bash
export OPENROUTER_API_KEY=...
ai-rex --base-url https://openrouter.ai/api/v1 --api-key-env OPENROUTER_API_KEY -m openai/gpt-4o-mini -i "say OK" --no-tools
```

Base URL `https://openrouter.ai/api/v1` (the client adds `/chat/completions`, giving OpenRouter's documented
`https://openrouter.ai/api/v1/chat/completions`). Model names are OpenRouter's `vendor/model`. Tested: **not run
(no key)**.

### Other OpenAI-compatible services

Any service that offers `POST <path>/chat/completions` works the same way: `--base-url` = the URL without
`/chat/completions` (a bare host gets `/v1`), key in `AI_REX_API_KEY` or named with `--api-key-env`. Examples:
NVIDIA NIM, a local vLLM, Ollama (`http://127.0.0.1:11434`), llama.cpp. A path that does not end in `/v1` works
too (Gemini `/v1beta/openai/`, Azure deployment paths; the `?api-version=` query is kept), as long as the service
accepts `Authorization: Bearer`.

### Anthropic (native Messages API)

Supported: `/v1/messages` with `x-api-key`. `auto` selects it when the URL host is `anthropic.com`; `--provider
anthropic` selects it explicitly. Default URL `https://api.anthropic.com`, default model `claude-sonnet-5-5`. Tested: key-missing error only; the call
itself **not run (no key)**.

```bash
export ANTHROPIC_API_KEY=...
ai-rex --provider anthropic -m claude-sonnet-5-5 -i "say OK" --no-tools
# without the key: "provider anthropic needs an API key: set ANTHROPIC_API_KEY ..." (exit 2, tested)
# the output token limit (default 32000 for Sonnet/Opus, 8192 otherwise):
ai-rex --provider anthropic --max-tokens 4096 -i "say OK" --no-tools
```

### Gemini (OpenAI-compatible endpoint)

The native Gemini API is removed (cleanup step 6; policy: upstream OpenAI chat-completions format only). ai-rex
requests `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` with `Authorization: Bearer <key>`.
`--provider gemini` (also `AI_REX_PROVIDER=gemini` and `provider = gemini` in `rex.config`) is kept as a shortcut for
exactly that: OpenAI wire format, default base URL the one above, default model `gemini-3.8-flash`, key from
`GEMINI_API_KEY`, else `GOOGLE_API_KEY` (no key: an error naming both). An old native base URL (the bare host
`https://generativelanguage.googleapis.com`) is upgraded to the OpenAI-compatible one; any other `--base-url` is kept
as given. Tested: a recorded-fixture test against a local stand-in server (path, Bearer key, streaming) and the
mapping tests; the call to Google itself **not run (no key)**.

```bash
export GEMINI_API_KEY=...
ai-rex --provider gemini -i "say OK" --no-tools
# the same, spelled out:
ai-rex --base-url https://generativelanguage.googleapis.com/v1beta/openai/ --api-key-env GEMINI_API_KEY        -m gemini-3.8-flash -i "say OK" --no-tools
```

In `rex.config`: `provider = gemini` (fills URL and model) with `api_key_env = GEMINI_API_KEY`, or the spelled-out `base_url`.

## Keeping the settings in a file (optional)

A YAML file passed with `--config` carries the endpoint (it is not read otherwise). Example,
`scripts/ai-rex-claude-cli.example.yaml` is the same shape:

```yaml
liteLLM:
  base_url: "http://127.0.0.1:4000"
  api_key: "dummy"        # a key VALUE lives in this file: keep it out of git, or use the environment instead
  model: "haiku"
  provider: "openai"      # openai (default) or anthropic (gemini: use openai + the Gemini OpenAI URL here)
  timeout: 300
```

```bash
ai-rex --config ~/.config/ai-rex/config.yaml -i "say OK" --no-tools
```

Using `--config` also turns the file's other settings on (permission rules, hooks, MCP servers).

## What was tested

2026-11-28, Windows 11, Python 3.14.7, ai-rex from a git checkout (`py -3 -P -m runtime`).

| Path | Result |
|---|---|
| kiko, one-shot, no tools (default endpoint, `--base-url`, `AI_REX_BASE_URL`) | passed |
| kiko, multi-step with tools, model `haiku` (a Claude CLI gateway model) | passed, 5 tool calls |
| LiteLLM 1.111.0 in front of kiko, same multi-step run | passed (needs master key, `PYTHONUTF8=1` on cp1251) |
| Errors: closed port, native provider without key, `--api-key-env` of an unset variable | expected one-line errors |
| Claude CLI gateway setup commands, gateway started by hand | not re-run |
| OpenAI, OpenRouter, Anthropic native, Gemini (OpenAI endpoint) | not run (no key in the environment) |

Keys were never printed. kiko was not started, stopped or reconfigured.

## Gaps

- The bridge modes (`--jsonl`, `--acp`) read `rex.config` only when it is named with `--config PATH`; without it
  they still use the older YAML config. A run from a git checkout has no install folder, so it reads `rex.config`
  only through `--config` or `AI_REX_CONFIG`. There is no `--save`; edit the file.
- No flag for the key value, by design; there is no flag to select a kiko model class or to list the endpoint's
  models (`/models` inside the REPL lists them; `curl <base>/v1/models` outside).
- Azure OpenAI deployment paths are reached as given (`.../openai/deployments/NAME?api-version=...`), but Azure's
  `api-key` header is not sent (only `Authorization: Bearer`), so key-based Azure still needs a LiteLLM proxy.
- `ai-rex` sends the key as `Authorization: Bearer` only; an endpoint that needs another header cannot be used
  directly (LiteLLM can sit in front).
- Anthropic native has no flag for the API version header or beta features.
- The kiko export (`/kiko/v1/export?format=litellm`) answered `no route` on the kiko that was running during the
  test (older version); the docs name it as available in newer kiko versions.
- The direct providers (OpenAI, OpenRouter, Anthropic, Gemini) are untested live: no key was available.
- LiteLLM 1.111.0 will not start without a master key and crashes on a cp1251 Windows console without
  `PYTHONUTF8=1`; both are LiteLLM behaviours, documented above, not ai-rex bugs.
- The `cgw` registration commands are copied from the kiko repo's `docs/CLAUDE-CHAIN-WINDOWS.md` and were not
  re-run; a different kiko version may name them differently.

## Possible future path: ai-rex calls `claude -p` directly (not implemented)

Today the Claude CLI path goes through kiko's cgw: the gateway emulates tool calls with a JSON envelope, parses the
CLI's native XML markup, and salvages a trailing envelope from a reply. ai-rex itself never starts `claude`.

A direct provider would let ai-rex run `claude -p` itself. It would reuse kiko's cgw module as the single source (an
import, no edited copy), so the emulation logic stays in one place.

- Pros: one process fewer; nothing has to be started beforehand.
- Cons: needs the Claude CLI installed on the machine; a new `claude` process for every request, so slower than a
  running kiko.

Status: documented only. It will be built if someone needs it.

## Using rex.config

`rex.config` keeps the endpoint, model, shell and allow buffer in one INI file, so plain `ai-rex` needs no
environment variables. The installer (`install.sh`, `scripts/install_ai_rex.py`) creates
`<install>/rex.config` from `rex.config.example` only when it is missing and never overwrites it; the example is
refreshed on every install. The commented template, with every key, is `rex.config.example` in the install folder
and in the repository root.

**Which file is read** (the first that applies; never a file in your home folder or the current directory):

1. `--config PATH` (a `.yaml` / `.yml` path is the older YAML config instead);
2. the environment variable `AI_REX_CONFIG=PATH`;
3. `<install>/rex.config`, when ai-rex runs from a portable install (the folder holding `.ai-rex-install`). For the
   Windows zip that folder is `rex\` (`%USERPROFILE%\apps\ai-rex\rex\rex.config` after `install.cmd`, or
   `payload\rex\rex.config` when run unzipped); the zip ships the marker since cleanup step 5.

A file named by 1 or 2 that does not exist is an error. A run from a git checkout without 1 or 2 reads no file at all (a `rex.config` in the repository root is **not** picked up; pass `--config rex.config` or set `AI_REX_CONFIG`).

**Context window.** When ai-rex cannot learn a model's context size (the endpoint does not report it and the model is not in the built-in table) it assumes 32k and warns once. Fix it with `context_window = 131072` in that model's `[backend.NAME]` section; it applies to the `model` of that section only (a different `-m` model does not inherit it). Order: env `AI_REX_AGENT__CONTEXT_WINDOW` > `rex.config` > endpoint probe > built-in table > 32k. `ai-rex --show-config` prints the value and where it came from. The warning names the place for the config in use: `[backend.NAME]` of the rex.config path, the `models.<name>.context_window` key of a YAML config, or `--config` when no file is read.

**Precedence of every setting:** command-line flag > environment variable > `rex.config` > built-in default. For
example `-m opus` beats `AI_REX_MODEL`, which beats `model =` in the file, which beats the default `sonnet`. For the
endpoint: `--base-url` > `--port` > `AI_REX_BASE_URL` > `AI_REX_PORT` > `base_url` in the file >
`http://127.0.0.1:4000`.

**Sections** (other section or key names are an error that names the file and the line):

| Section | Keys | Meaning |
|---|---|---|
| `[backend]` | `default` | the backend used when neither `--backend NAME` nor `AI_REX_BACKEND` picks one |
| `[backend.NAME]` | `provider`, `base_url`, `model`, `api_key_env`, `timeout`, `max_tokens`, `context_window` | one endpoint; the example has `kiko`, `litellm`, `gemini`, `openrouter`, `openai`, `claude` |
| `[tools]` | `shell`, `shell_path` | shell for the bash tool and `!` commands; the installer records it (Windows: Git Bash or your choice; Linux/macOS/BSD: `$SHELL`) |
| `[permissions]` | `allow_buffer_size` | how many paths an "allow always" answer remembers per workspace (0 = off) |

**Choosing a backend:** `--backend NAME` > `AI_REX_BACKEND=NAME` > `[backend] default`. An unknown name is an error
that lists the backends in the file (exit 2).

```sh
ai-rex --show-config                      # what is in effect and where each value comes from
ai-rex --backend openai --show-config     # the same for another backend, without running anything
ai-rex --backend litellm -i "say OK" --no-tools
```

`--show-config` prints one line per setting with its origin (`--backend`, `env AI_REX_MODEL`,
`file <path>:<line>`, `default`); keys show only as `set` or `missing`.

**API keys never go into the file.** `api_key_env` holds the NAME of the environment variable that holds the key
(`api_key_env = OPENROUTER_API_KEY`). Keys named `api_key`, `key`, `token`, `secret` or `password` are refused with
the file and line in the message (exit 2); no error ever repeats a value from the file. Order for the key:
`--api-key-env NAME` > `api_key_env` in the file > `AI_REX_API_KEY` > the provider's own variable
(`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` / `GOOGLE_API_KEY`) > `LITELLM_API_KEY`; a local kiko needs none. A backend
with `api_key_env` uses only that variable: when it is unset ai-rex stops with an error naming it and never falls
back to `AI_REX_API_KEY` (key isolation, cleanup step 5; before, `AI_REX_API_KEY` beat the file's `api_key_env`).

Checked 2026-11-28 on Windows 11 with a portable install: `--show-config`, `--backend openai`, `AI_REX_BACKEND` +
`AI_REX_MODEL`, an unknown backend and an `api_key =` line all behave as described.

## Bare `rex rt` and a kiko key

Bare `rex rt` reads the built-in gateway file (kiko on 127.0.0.1:4000). If kiko has authentication on, set
`KIKO_API_KEY` in the environment: `rex rt` then uses the built-in `gateway-key.toml` (every model names
`KIKO_API_KEY`) and sends the key as a bearer token. With the variable unset, no key is sent. An own file
(`AI_REX_GATEWAY` or `<install folder>/gateway.toml`) always wins.
