# rex startup banner - 5 variants

Date: 2026-11-28. Status: design proposal, no code. Pick one (or mix) and implement it in the TUI/REPL start-up code.

## Common rules

- Max width 78 columns; max 12 lines (variant 3 is 12 with its shadow and hint line). Every line was measured with wide chars counted as 2 (none are used).
- Each variant has a Unicode form, a pure-ASCII fallback (use when the console cannot print UTF-8 or `TERM=dumb`), and a 2-line compact form for terminals narrower than 60 columns (shown in Unicode and ASCII).
- Placeholders: `0.4.2` = rex version, `sonnet via kiko` = model/backend, `C:\private\rex` = workspace path.
- No ANSI codes in this file. Colours are theme roles per variant; always honour `NO_COLOR`.
- Logos are original; the dino is a small T-rex and the pun stays on one line.

## 1. Welcome card

Unicode:
```
╭──────────────────────────────────────────────────────────────╮
│                                                              │
│  ▟▛ rex 0.4.2                                                │
│  Welcome. Ready when you are.                                │
│                                                              │
│  cwd    C:\private\rex                                       │
│  model  sonnet via kiko                                      │
│                                                              │
│  /help  commands      Ctrl+C  stops a tool                   │
│  rex.config sets defaults                                    │
│                                                              │
╰──────────────────────────────────────────────────────────────╯
```

ASCII fallback:
```
+--------------------------------------------------------------+
|                                                              |
|  ## rex 0.4.2                                                |
|  Welcome. Ready when you are.                                |
|                                                              |
|  cwd    C:\private\rex                                       |
|  model  sonnet via kiko                                      |
|                                                              |
|  /help  commands      Ctrl+C  stops a tool                   |
|  rex.config sets defaults                                    |
|                                                              |
+--------------------------------------------------------------+
```

Compact (< 60 columns), Unicode then ASCII:
```
▟▛ rex 0.4.2 · sonnet via kiko
   C:\private\rex · /help
```
```
## rex 0.4.2 . sonnet via kiko
   C:\private\rex . /help
```

Style: quiet rounded card, tiny 2-glyph logo, label/value rows.
Use: default for interactive `rex` and `ai-rex`; cheapest to render and easiest to read.

Colours: logo = accent, `rex 0.4.2` = bold, labels (cwd/model) = dim, values and paths = normal/dim, `/help` and `Ctrl+C` = accent, border = dim.

## 2. Block-letter logo

Unicode:
```
╭────────────────────────────────────────────────────────────────────────╮
│                                                                        │
│  █▀▀█  █▀▀  ▀▄ ▄▀    v0.4.2                                            │
│  █▄▄▀  █▀▀    █      Welcome. Ready when you are.                      │
│  █  █  █▄▄  ▄▀ ▀▄    an agent that works in your terminal              │
│                                                                        │
│  cwd    C:\private\rex                                                 │
│  model  sonnet via kiko                                                │
│                                                                        │
│  /help commands    Ctrl+C stops a tool    rex.config sets defaults     │
│                                                                        │
╰────────────────────────────────────────────────────────────────────────╯
```

ASCII fallback:
```
+------------------------------------------------------------------------+
|                                                                        |
|  ####  ###  ## ##    v0.4.2                                            |
|  ####  ###    #      Welcome. Ready when you are.                      |
|  #  #  ###  ## ##    an agent that works in your terminal              |
|                                                                        |
|  cwd    C:\private\rex                                                 |
|  model  sonnet via kiko                                                |
|                                                                        |
|  /help commands    Ctrl+C stops a tool    rex.config sets defaults     |
|                                                                        |
+------------------------------------------------------------------------+
```

Compact (< 60 columns), Unicode then ASCII:
```
█▀▀█ █▀▀ ▀▄▀  rex 0.4.2
sonnet via kiko · C:\private\rex
```
```
#### ### ###  rex 0.4.2
sonnet via kiko . C:\private\rex
```

Style: 3-row block-letter REX beside version, welcome and subtitle; details underneath (11 lines).
Use: first run, about/`--version` screen, or when a bigger splash is wanted.

Colours: block letters = accent (the X may use accent2 as a flourish), `v0.4.2` = dim, welcome = bold, labels = dim, hint row = dim with commands in accent, border = dim.

## 3. Turbo Vision window

Unicode:
```
╔═[■]═════════════════════════ rex 0.4.2 ══════════════════════════╗
║                                                                  ║▒▒
║  Welcome to rex, the AI coding agent.                            ║▒▒
║  Folder  C:\private\rex                                          ║▒▒
║  Model   sonnet via kiko                                         ║▒▒
║                                                                  ║▒▒
║  Tips    /help  lists commands                                   ║▒▒
║          Ctrl+C  stops a tool                                    ║▒▒
║          rex.config  sets defaults                               ║▒▒
╚══════════════════════════════════════════════════════════════════╝▒▒
  ▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒
 F1 Help   Ctrl+C Stop   F10 Menu
```

ASCII fallback:
```
+=[*]========================= rex 0.4.2 ==========================+
|                                                                  |::
|  Welcome to rex, the AI coding agent.                            |::
|  Folder  C:\private\rex                                          |::
|  Model   sonnet via kiko                                         |::
|                                                                  |::
|  Tips    /help  lists commands                                   |::
|          Ctrl+C  stops a tool                                    |::
|          rex.config  sets defaults                               |::
+==================================================================+::
  ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
 F1 Help   Ctrl+C Stop   F10 Menu
```

Compact (< 60 columns), Unicode then ASCII:
```
[ rex 0.4.2 ] sonnet via kiko
  C:\private\rex  -  F1 Help
```
```
[ rex 0.4.2 ] sonnet via kiko
  C:\private\rex  -  F1 Help
```

Style: double-line framed window, title in the top border, close gadget, 2-col TV shadow, hotkey hint line (12 lines incl. shadow and hint, width 70).
Use: inside the toolkit (`rex` TUI) as a real window/startup dialog; without the shadow row and hint it is 10 lines.

Colours: frame = bright white on blue, title = bold white, text = light grey on blue, shadow = dark grey, hint line = black on grey with hotkeys in red (theme roles frame/title/text/shadow/status).

## 4. Mascot

Unicode:
```
╭────────────────────────────────────────────────────────────────────╮
│                                                                    │
│      ▄████▄       rex 0.4.2                                        │
│      █ ●███▄▄     Welcome. Roar (good boy).                        │
│   ▗▖ ██████▀▀                                                      │
│   ▐█▄██████       cwd    C:\private\rex                            │
│    ▀█▀ ▀█▀        model  sonnet via kiko                           │
│                                                                    │
│  Tips   /help   Ctrl+C stops a tool   rex.config sets defaults     │
│                                                                    │
╰────────────────────────────────────────────────────────────────────╯
```

ASCII fallback:
```
+--------------------------------------------------------------------+
|                                                                    |
|       ____        rex 0.4.2                                        |
|      / o  \__     Welcome. Roar (good boy).                        |
|   ,_/  ____  >                                                     |
|    \_/ |  |       cwd    C:\private\rex                            |
|       _|  |_      model  sonnet via kiko                           |
|                                                                    |
|  Tips   /help   Ctrl+C stops a tool   rex.config sets defaults     |
|                                                                    |
+--------------------------------------------------------------------+
```

Compact (< 60 columns), Unicode then ASCII:
```
▄█▄ rex 0.4.2 · roar!
sonnet via kiko · C:\private\rex
```
```
### rex 0.4.2 . roar!
sonnet via kiko . C:\private\rex
```

Style: small chibi T-rex (rex = a dog name and a dinosaur) beside the text; one tasteful pun line.
Use: friendly REPL (`ai-rex`) start; hide with a `--quiet` option.

Colours: mascot = accent, eye = bold white, name = bold, welcome = normal, labels = dim, tips = dim with commands in accent, border = dim.

## 5. Status-style line

Unicode:
```
────────────────────────────────────────────────────────────────────────────
 ▌rex▐ 0.4.2 │ sonnet via kiko │ C:\private\rex
  /help · Ctrl+C stops a tool · rex.config sets defaults
────────────────────────────────────────────────────────────────────────────
```

ASCII fallback:
```
----------------------------------------------------------------------------
 [rex] 0.4.2 | sonnet via kiko | C:\private\rex
  /help . Ctrl+C stops a tool . rex.config sets defaults
----------------------------------------------------------------------------
```

Compact (< 60 columns), Unicode then ASCII:
```
rex 0.4.2 │ sonnet via kiko
/help · Ctrl+C stops a tool
```
```
rex 0.4.2 | sonnet via kiko
/help . Ctrl+C stops a tool
```

Style: no box; two thin rules around a one-line status and a tips line (4 lines total).
Use: small panes, scripted or long sessions, when scrollback is precious; good default for `ai-rex`.

Colours: `rex` pill = accent bold, version = dim, separators = dim, model = normal, path = dim (truncate the middle with ... if too long), tips = dim with commands in accent, rules = dim.
