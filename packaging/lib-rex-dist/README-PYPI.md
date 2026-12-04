# lib-runtime-rex

The rex agent runtime as a library: an agent with tools, a role profile and a session store in five lines of
Python. Standard library + [kikolib](https://pypi.org/project/kikolib/) +
[rexlib-py](https://pypi.org/project/rexlib-py/). Any OpenAI-compatible endpoint works as the model backend;
`port` is the port of a local gateway such as kiko on 127.0.0.1:4000.

```
pip install lib-runtime-rex
```

## Five lines

```python
from lib_runtime_rex import Config, Runtime

cfg = Config(model="nemotron-ultra", port=4000, db="~/.rex/hans.db", profile="hans")
with Runtime(cfg) as rex:
    print(rex.ask("Which button closes a ticket?"))
```

`start()` (the `with`) loads the role profile, opens the database and builds the agent; every turn is written to
the database (transcript under `Config.session`, one audit event per turn). `db` is the runtime's own store, one
file per role; another program's database (for example kiko's `kiko.db`) is refused, never written to.

## Three lines: a prompt in the terminal

```python
from lib_runtime_rex import run
run(model="nemotron-ultra", port=4000, db="~/.rex/hans.db", profile="hans")
```

The same as `rex rt -m nemotron-ultra --port 4000` with the Hans profile: one line is one turn; `exit`, end of
input or Ctrl+C ends it.

## Role profiles

A profile is a TOML file plus an instruction layer (`agents/<layers>/LAYER.md` beside it):

```toml
description = "Hans: answers users' questions from the user guide; never changes anything"
layers = "roles/hans"
tools = ["fileops"]
local_tools = true
```

`profile="hans"` is built in; `profile="./roles/kurt.toml"` loads your own. Read-only is enforced by the engine:
reads are allowed, every write or command asks, and a `Runtime` has no one to ask, so every such call is denied.

## Keys

Never in code or profiles: `Config(api_key_env="MY_KEY_VAR")` names the variable. A local gateway on loopback
needs none. Settings you leave out fall back to the `AI_REX_*` variables of rex (`AI_REX_API_KEY`, ...).

## API

`Config`, `Runtime` (`start`, `stop`, `ask`, `stream`, `reset`, `status`, `banner`), `run`, `Profile`,
`load_profile`, `ConfigError`, `Agent`, `AgentEvent`, `__version__`. Everything under `ai_runtime_rex` is
internal. MIT licence.
