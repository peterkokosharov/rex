# rex user guide

For people who use rex and do not want to read code. rex is a coding assistant that runs in your terminal and talks to
an AI model you have configured (by default through a local gateway called kiko). Every command below was checked
against the program and its `--help` output.

Sections: 1 Install - 2 The `rex` command - 3 The interactive prompt - 4 Tools and permissions - 5 One-shot and pipes -
6 Configuration - 7 IDE terminals - 8 Where rex runs (container) - 9 Troubleshooting.

## 1. Install once

You need Python 3.12 or newer. Nothing else is installed system-wide: everything goes into ONE folder, and deleting
that folder removes rex.

**Windows**

1. Open a terminal in the rex download folder.
2. Run (the folder name is your choice, for example `C:\Users\you\apps\ai-rex`):

   ```
   python scripts/install_ai_rex.py C:\Users\you\apps\ai-rex --path
   ```

   `--path` puts the folder on your user PATH so `rex` works from any folder. Use `--no-path` to skip that; without
   either option the installer asks one question.
3. Close and reopen your terminal and your IDE (IntelliJ, VS Code). The PATH change is only seen by programs started
   afterwards.
4. Test it: `rex doctor`.

**Linux / macOS**

1. In the rex download folder run `./install.sh` (default folder `~/.local/share/ai-rex`; the wrappers `ai-rex` and
   `rex` go to `~/.local/bin`). Use `./install.sh /some/folder` for another place.
2. Restart your terminal and IDE, then run `rex doctor`.

**Update**: run the same install command again. Your `rex.config` is never overwritten.

**Uninstall**: Windows - run `uninstall.cmd` in the install folder (it also removes the PATH entry it added).
Linux/macOS - run `./uninstall.sh` (or the one in the install folder). Both ask one y/N question before removing
traces of older installs.

## 2. The `rex` command

```
rex [help | doctor | sysinfo [--json] | rt ARGS | cli | ui | web | --version]
```

| Command | What it is | Works where |
|---|---|---|
| `rex rt` | The assistant. With no arguments it opens the rex prompt (section 3); with options or text (`rex rt -i ...`) it is the engine `ai-rex` and answers once (section 5). | Everywhere: a terminal, a pipe, a script, an IDE run window. Needs nothing else. |
| `rex ui` | A desktop window. | Not built yet. |
| `rex web` | A browser interface. | Not built yet. |
| `rex doctor` | Tells you which of the above work on this machine, and why. | Everywhere. |
| `rex sysinfo` | Tells you where rex runs (system, terminal or IDE, container, channel) and how each value was found. `--json` for scripts. | Everywhere. |
| `rex help` | Prints the short usage text. | Everywhere. |

`rex rt --help` lists every option of the engine. `rex rt X` (any arguments) is exactly the same as the older
command `ai-rex X`. A bare `rex rt` is the rex prompt below; a bare `ai-rex` is the full ai-rex prompt.

**Reading `rex doctor`**. Example (run from a git checkout inside a script, so several lines say "no"):

```
rex doctor: rex 0.5.1, Python 3.14.7 (...\python.exe)
  terminal        no   stdin or stdout is not a terminal (pipe, script or IDE run window)
  display         yes  Windows desktop
  py-vision-free  no   not in ...\vendor\py_vision_free and not installed in this Python
  config          no   none (no install folder (running from a checkout))
  backend         yes  HTTP 200 from http://127.0.0.1:4000/health
modes:
  rex rt   works
  rex ui   no: not built yet
  rex web  no: not built yet
```

How to read it: each line is a check, `yes` or `no`, with the reason. `terminal` = you are in a real terminal;
`display` = a desktop exists; `config` = an installed `rex.config`
was found; `backend` = the model gateway answers. The `modes:` block is the result. For daily work you only need
`rex rt works` and `backend yes`.

## 3. The interactive prompt (`rex rt`, `ai-rex`)

1. Open a terminal in the folder of the project you want to work on.
2. Run `rex rt` (the rex prompt) or `ai-rex` (the full prompt with every command of the table below).
3. Type a request in plain language, for example `Which files in this folder are Python tests?`, and press Enter.

**`rex rt` (no arguments)** is the smaller prompt built on rexlib (`rexlib.cli`). Same banner, same tools (fileops,
edit, bash, git, webfetch, websearch; always local, no Docker guard) and the same rule: reads are allowed, every
write or command asks (`[y] once  [a] always  [N] deny`; "always" covers exactly the same call until you leave);
webfetch and websearch ask every time and never offer "always". The question shows the whole command: long lines
are wrapped, a long run of blanks shows as `<300 spaces>` and invisible characters as `<U+200B>`. A command longer
than 20 lines shows a warning with how much is hidden, an extra answer `[v] view all` (prints everything, then asks
again) and no "always". Ctrl+C at the question cancels the answer. Its commands: `/help`, `/tools` (each tool and whether it runs, asks or is forbidden), `/cost` (today's
spend per model class and this session's), `/model [NAME]` or `/class [NAME]` (show the targets or switch),
`/reset`, `/quit` (`/exit`, `/q`). Ctrl+C stops the answer; Ctrl+C again at the prompt, or Ctrl+D, leaves. In a
pipe (`type questions.txt | rex rt`) each line is one question, the lines are echoed, and anything that would ask
is denied. The models come from a gateway file (TOML): `AI_REX_GATEWAY=PATH`, else `<install folder>/gateway.toml`,
else the built-in one (classes `main` = sonnet then haiku, `small` = haiku, `large` = opus then sonnet, all through
kiko on 127.0.0.1:4000). No `!` commands, `/allow`, `/mcp`, sessions or history here: use `ai-rex` for those.

The rest of this section describes the full prompt of `ai-rex`.

**The banner.** On start you see lines like these (details vary):

```
>> rex 0.5.1 . sonnet via kiko
   C:\work\myproject . /help
tools: local (Docker not found) - reads allowed, every write or command asks first
shell: Git Bash (C:\Program Files\Git\bin\bash.exe; bash syntax)
Commands: /help /model /models /timeout /context /reset /shell /mcp /allow /doctor /exit  |  ! <command> runs locally  |  Ctrl+C interrupts, Ctrl+D exits
```

- `sonnet via kiko`: the model and the backend that serves it (kiko = the local gateway to your subscription).
- The second line is the **workspace**: the folder rex works in. It reads and changes files only here.
- `tools:` the **tools mode**. Local mode (no Docker) means reads are allowed and every write or command asks first.
- `shell:` which shell runs commands (see section 6).

**Slash commands.** Type them at the prompt. `/help` lists them. All of them:

| Command | What it does | Example |
|---|---|---|
| `/help` | Lists the commands. | `/help` |
| `/model [NAME]` | Shows or changes the model. | `/model opus` |
| `/models` | Lists the models the gateway offers (the current one is marked `*`). | `/models` |
| `/timeout [N]` | Shows or sets the wait per model step, in seconds. | `/timeout 900` |
| `/context` | Shows how full the conversation memory is, model, timeout. | `/context` |
| `/reset` | Starts a new conversation (forgets the current one). | `/reset` |
| `/shell COMMAND` | Runs a command on your machine, no model involved. Same as `! COMMAND`. | `/shell git status` |
| `/mcp` | Lists configured MCP servers (extra tool providers) and their tools. | `/mcp` |
| `/allow ...` | The allow buffer (section 4). | `/allow list` |
| `/doctor` | Checks the system state. | `/doctor` |
| `/exit` | Leaves (also `/quit`, `/q`). | `/exit` |
| `/agent` | Shows max steps, the tool list and the model. | `/agent` |
| `/chat TEXT` | Sends TEXT to the assistant (same as just typing it). | `/chat explain main.py` |
| `/clear` | Clears the screen. | `/clear` |
| `/config` | Shows the settings (keys are never shown). `/config show KEY`, `/config set KEY=VALUE`. | `/config show liteLLM.model` |
| `/guard start`, `stop`, `status` | Starts or stops the Docker guard container (section 4). | `/guard start` |
| `/history` (`show`, `clear`, `export FILE`) | The conversation history. | `/history export chat.json` |
| `/local` | Toggles local tools (section 4). | `/local` |
| `/session` | Reserved; prints "not implemented yet". | `/session` |
| `/skills` | Manages skills (instruction packs the assistant can load). | `/skills` |
| `/tool NAME ...` | Runs one tool directly, without the model. | `/tool git operation=status` |
| `/verbose` | Toggles more output. | `/verbose` |

**`! <command>`.** A line starting with `!` runs on your machine at once and is never sent to the model:
`! dir` or `! git log --oneline -5`.

**Keys.** Ctrl+C stops the running request (and answers "deny" to a permission question). Ctrl+D at an empty prompt
leaves rex. Up/down arrows recall earlier lines; the history is kept in the install folder under `state/`.

## 4. Tools and permissions

**The tools.** `/agent` prints the list the assistant can use, for example:

```
Max steps: 60
Tools: fileops, bash, edit, webfetch, websearch, git, render_diagram, load_skill, read_skill_file
Model: sonnet
```

| Tool | What it does | Asks first? |
|---|---|---|
| `fileops` | Read, list, glob (find by name pattern) and grep (search text) files; also write and edit. | Read, list, glob, grep: no, except secret files (read, grep, write, edit of one: yes, see "Secret files"). Write, edit: yes. |
| `bash` | Runs a command in your configured shell (for example a test run). | Yes, unless every command in it is on rex's allowed list (see "Allowed and denied commands"). |
| `edit` | Replaces exact text in an existing file and shows a diff preview. | Always |
| `webfetch` | Downloads one web page as text. Local and private addresses are refused. | Always |
| `websearch` | Searches the web (Brave, Bing, DuckDuckGo) and merges the results. | Always |
| `git` | status, diff, log, show: no. add, commit, branch, checkout: yes. | Only for changes |
| `render_diagram` | Turns Mermaid diagram text into an SVG or PNG file in `<workspace>/diagrams/`. | Yes (it writes a file) |
| `load_skill` | Loads a skill's instructions when a task matches it. | No |
| `read_skill_file` | Reads a file from inside a skill's folder. | No |

MCP tools (from `/mcp`) also ask first. The `task` tool (start a helper agent) exists in the code but is not
implemented in this build, so it is not in the list.

**The rule: reads are allowed; every write or command asks first.** Reading is harmless, so the assistant does it
freely inside the workspace. Anything that changes a file, runs a command or uses the network stops and asks you.

**The question.** It looks like this:

```
Permission needed: bash: mvn -q -o test
Allow? [y] once  [a] always  [f] always for src/  [N] deny:
```

| Answer | Meaning |
|---|---|
| `y` | Allow this one call. |
| `a` | Allow always: remember it (for files, the path; for commands, the command rule). |
| `f` | Allow always for the whole folder (offered for file access). |
| Enter or anything else (`n`) | Deny. The assistant is told and carries on without it. |

**The allow buffer** is the memory of your "always" answers for files, one per workspace.

| Command | What it does |
|---|---|
| `/allow list` | Shows the remembered paths, their kind (read, write, exec) and when each was last used. |
| `/allow remove PATH` | Forgets one path. |
| `/allow clear` | Forgets everything for this workspace. |
| `/allow size [N]` | Shows or sets how many entries it keeps (0 = off; default 1024; the oldest unused go first). |

It never remembers paths outside the workspace. Where it is stored: one small file per workspace in the folder
`allow-buffer/` under `<install folder>/state/` (a git checkout uses `<workspace>/.ai-rex/` instead; the variable
`AI_REX_STATE_DIR` moves it). `rex rt --allow-buffer-list` prints it without starting the prompt.

### Allowed and denied commands

rex decides every `bash` command with two plain text files that ship with it: `bash-allow.txt` (about a hundred
commands that only read and print, such as `ls`, `cat`, `grep`, `git status`) and `bash-deny.txt` (commands rex never
runs: shutting the machine down, logging out, killing itself or every process, `sudo` and `su`, formatting disks). One
command per line, `#` starts a comment. The order is: a denied command is refused in every mode, also with
`--dangerously-skip-permissions`; a command that is not on the allowed list asks (also with that flag: the answer is
never given for you); a command on the allowed list runs without a question, unless it writes a file, sets a variable,
uses a value only known at run time, names a path outside the workspace or a secret file.
It also asks when it reads a file by `<` from outside the workspace or a secret file, and when a `..` leads to a
secret. In 0.5.0 (step 7q) rex does not guess from the command text where the disk can answer: it looks at the real files.
An allowed reader runs without a question when every file it could reach is inside the workspace (links resolved), is
no secret, has no Windows 8.3 short name, and there are not more than 20000 of them (and the check takes under 2 s);
otherwise, and on any error, it asks.
- an unquoted glob (`* ? [`) is expanded from the working folder, dotfiles included (more than bash would match):
  `cat *.py`, `wc -l src/*.py`, `head docs/*.md` run when the matches are clean; `cat *` asks when a `key.pem` or
  `.env` sits there. A brace group (`{a,b}`, `{1..3}`) always asks. Quoted patterns that the command reads itself
  pass: `grep 'a*b' f`, `find . -name '*.py'`. `ls`, `echo`, `printf`, `du`, `df` only print names and are exempt.
  A git pathspec glob, quoted or not (`git diff -- '*.py'`), is matched against the working tree the same way; a
  pathspec with `:` magic asks. `git ls-files '*.py'` is fine.
  7r: a bracket with `^` or a class (`[^x]`, `[[:alpha:]]`, `[[=i=]]`) asks, because bash and rex's matcher read it
  differently; a plain `[ab]` is fine. A glob in an input redirection (`cat < a/*`) is checked the same way.
  7s: an unquoted `**`, a glob with a `(...)` qualifier, `=cmd` or a `^` glob asks on every shell, and so does `C:x`; with zsh
  or another shell that is not bash/sh/dash (the real shell path counts), globs are checked conservatively: every unquoted glob asks.
- a recursive read walks the folder it names: `grep -r` / `-R`, `grep -d` with anything but `read` or `skip` (also
  abbreviated: `--dir=rec`), `rg` over a folder or with no path (hidden files count too, because an ignore file can
  whitelist them with `!` lines), `diff` over folders. `grep -rn x src` and `rg TODO src` run when `src` is clean and
  ask when it holds `.env`; `grep -r x .` and plain `rg TODO` ask in a git repository (they reach `.git`).
  `git diff --no-index` (and `git diff A B` outside a repository) still asks.
- `cd` is followed: with exactly one literal path inside the workspace (`cd src`) the later relative paths count from
  that folder (`cd src && cat .env` asks), `cd` into a secret folder (`.git`, `.ssh`, ... also through `src/../.git`
  or a link) asks, and so do `cd`, `cd -`, `cd ~`, `cd ..`, `cd $X`. The folder before the `cd` stays a candidate (a
  `cd` may sit in a subshell or a pipe), so both are checked. 7r: a `..` anywhere in a `cd` path asks (links make
  `cd l/..` differ between shells); file names after `<` / `<>` count from the new folder too.
- a word that starts with `~` other than `~` or `~/...` (`~+`, `~-`, `~user`, `~1`) asks on every OS.
- a name or link that hides a secret: any path part like `ENV~1` or `GIT~1` (a Windows 8.3 short name, on every OS), a
  name that is a link leading outside the workspace or to a secret (`cat notes`), asks. Git revisions (`HEAD~1`) are fine.
- `printf -v NAME` (it sets a shell variable such as `PATH`) asks; `printf` without `-v` is fine.
- secret names include `.env*` (`.envrc`, `.env1`, `.env_bak`), `#.env#`, `id_rsa*` / `id_dsa*` / `id_ecdsa*` /
  `id_ed25519*` with any suffix (`id_rsa_github`, `id_ed25519_sk`); `*.pub` stays harmless.
- `fc` (the bash history builtin; it is allowed for cmd.exe only) and `git log --show-signature` or a `%G` format
  (they run gpg).

**What the allowed file can say.** One line per command, `#` starts a comment:

| Line | Meaning |
|---|---|
| `ls` | Always allowed. |
| `git sub status\|diff\|log` | Allowed only when the first plain word (or the first two) matches. |
| `find not -exec*\|-delete` | Allowed only when NO argument matches (fnmatch, case-folded). A long option that is an abbreviation of a `--pattern*` also counts (`--out` for `--output*`). |
| `rg only -i\|-n\|--glob\|--type` | Option allow-list: every option must be listed, else it asks. Letter case counts. A long option is matched by its exact name (`--glob=x` is `--glob`), so an abbreviation such as `--gl` asks. A short bundle `-in` needs each letter listed (digits are values). Everything after `--` is not checked. |
| `git subonly grep\|-n\|-i` | Like `only`, but only when the word `grep` is among the arguments. |
| `fc family cmd\|ps` | Allowed only in the cmd.exe or PowerShell dialect (`fc` is the history builtin in bash). |

An option allow-list beats a deny pattern: abbreviation (`--open-f` for `--open-files-in-pager`) and bundling (`-uo`)
cannot slip past it. Commands whose options or second argument can write a file, run a program or print the
environment are therefore not on the list at all and ask: `sort`, `uniq`, `xxd`, `tree`, `jq`, `date`, `file`.
`rg` and `git grep` are on it with an option list (no `--pre`, `--hidden`, `-u`, `--open-files-in-pager`).

The allowed file ends with a section `[always-ok]`: the read-only commands that the answer `a` may write into your own
allow file. It is an allow-list, not a block-list: any other command answered with `a` runs this once, like `y`
(and rex logs a short note). Your own files cannot add to this set, and "always" keeps the shipped option rules of a
command: if your file removed `rg` with `!rg` and you answer `a` later, `rg --pre` still asks.

**Why `python`, `make`, `bash`, `env`, `xargs`, `npm` and the like always ask.** They start other programs, so a
single "yes" would allow anything. They are never on the allowed list; an `a` answer for them is refused too, so they
ask every time (or you write them into the file by hand, knowing what that means).

**Your own lists.** You can add to both lists with files in rex's state folder (`<install folder>/state/` for a
portable install, else `~/.config/ai-rex/`; `AI_REX_STATE_DIR` moves it). The assistant cannot edit this folder.
rex reads the files once at start, so restart after an edit.

| File | What to write | Effect |
|---|---|---|
| `bash-allow.txt` | `make` (one command per line) | Allowed without a question. |
| `bash-allow.txt` | `!wc` | A command on the shipped list asks again. |
| `bash-allow.txt` | `opt-in sudo` | `sudo` (and the other privilege commands `su`, `doas`, `runas`) asks instead of being refused. With `--dangerously-skip-permissions` it is still refused. |
| `bash-deny.txt` | `[power]` on the first line, then `ls` | Refused in every mode. |

**How to add a command.** When rex asks about a command that is not on the list, answer `y` to run it once. The
answer `a` writes the command into your `bash-allow.txt` only when it is a read-only command of the `[always-ok]` set;
for everything else (`make`, `python`, `env`, `sudo` ...) it is the same as `y`. To allow such a command for good, write
it into your `bash-allow.txt` by hand, knowing what that means. A command that already is on the shipped list keeps its
rules (for example `find` always asks for `-exec` and `-delete`): your entry cannot widen them.

**A project can only make rex stricter.** A repository may carry `.ai-rex/bash-deny.txt`; its commands are added to
the denied list. A project `bash-allow.txt` is ignored with a warning: a cloned repository must never decide what runs
without a question. Nothing, in any file, removes a command from the shipped denied list. A mistake in one of your files
is never a loophole: a bad line in an allow file is skipped with a warning; a bad line in a deny file makes rex refuse
every `bash` command until you fix it (the message names the file and line); a file over 64 KB or 2000 lines counts as bad.

### Secret files

Some files hold passwords, keys and tokens. Whatever rex reads is sent to the model provider as part of the
conversation, so reading one of these is not harmless, and rex asks first even though reading is normally free.

**What counts as secret.** A folder named `.ssh`, `.aws`, `.gnupg`, `.kube`, `.docker`, `.password-store` or the
Claude folder, and any file in one. A file named `.env` or `.env.*` (but not `.env.example`, `.env.sample`,
`.env.template`), `*.env`, `.netrc`, `_netrc`, `.npmrc`, `.pypirc`, `.git-credentials`, `.pgpass`, `.my.cnf`,
`.htpasswd`, `credentials`, `credentials.json`, `secrets.yaml`, `secrets.yml`, `terraform.tfvars`, `*.tfstate`,
`id_rsa`, `id_dsa`, `id_ecdsa`, `id_ed25519` (not the `.pub` public keys), `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`,
`*.keystore`, `*.kdbx`, `*.keychain`, `*.keychain-db`, `.git/config`, `.kube/config` and `.docker/config.json`. Upper
and lower case, a trailing dot or space, a Windows `:stream` suffix, zero-width characters and look-alike letters
(a Cyrillic `e` in `.env`) do not hide a name. The full list is in `rex_tools/permissions/secret_paths.py`.

**How rex asks.** Reading, searching (`grep` with that file as the path), writing or editing one of these files asks,
with the reason "secret file". Listing a folder and finding files by name (`list`, `glob`) show names only and do not ask.
A `grep` over a whole folder silently skips secret files, so a broad search never prints a line of your `.env`. A
`bash` command that names a secret file always asks as well, and the allow buffer never remembers a secret path.

```
Permission needed: fileops: read .env   (secret file: .env may hold passwords, keys or tokens ...)
Allow? [y] once  [a] always  [N] deny:
```

| Answer | Meaning |
|---|---|
| `y` | Let rex read it this once. |
| `a` | Allow this exact file for good (a rule for this workspace; other secret files still ask). There is never a "whole folder" answer. |
| Enter or `n` | Deny. The assistant is told and goes on without it. |

**Globs, `..`, backups.** An argument with a glob that could match a secret name asks (`cat .e*`, `cat .*`,
`cat .[e]nv`, `cat id_r?a`); `.git/hooks/../config` is resolved before the check; an editor or backup copy (`.env~`,
`.env.bak`, `id_rsa.old`) counts as the secret.

**Git history is not scanned.** `git show HEAD:.env`, `git log -p`, `git log --all -p`, `git rev-list --objects` with
`git show <sha>` and `git cat-file` print what was ever committed, also a secret that was committed by mistake and
deleted later. rex looks at the names in the command, not inside git objects, so these commands run as ordinary
read-only git. Rotate a secret that was committed; do not rely on rex here.

**To allow one file permanently** without being asked, answer `a` once, or write the rule yourself in the
`permissions.allow` list of `rex.config`, for example `fileops(read:config/app.pem)`. A rule with a wildcard such as
`fileops(read:*)` does not count: the rule has to name the file.

**With `--dangerously-skip-permissions`.** The flag means "no questions", and a question about a secret must never
become a silent yes. So rex refuses every secret file and every command that names one, unless an allow rule names that
file exactly. Run without the flag to be asked, or add the rule above.

### Things rex never does

Whatever the mode, also with `--dangerously-skip-permissions`, rex refuses: shutting down, restarting, suspending,
logging out or locking the machine; stopping itself, its shell or every process; filling or formatting a disk; `sudo`,
`su`, `runas` and similar (unless you opt in, and then they still ask; see above). The exact list is the text file
`rex_tools/permissions/data/bash-deny.txt`, and your own additions go in your `bash-deny.txt`. A command that rex cannot
check (a command word built at run time, `$(...)`, a script file) asks, and is refused when permissions are skipped.

rex also never runs as root or Administrator, and there is no flag, variable or setting to allow it: started with `sudo`
or from an elevated ("Run as administrator") window it prints `rex refuses to run as root/Administrator` and exits with
code 5. Start it from a normal user account. The guard container runs as a normal user (uid 1000) too. Tools started
by rex refuse to run from an elevated process as well.

Git is checked too: the git tool refuses file paths outside the workspace (`../x`, absolute paths), and git commands that
make git run a program of the repository (`--ext-diff`, `--textconv`, `commit --no-verify` / `-n`, `difftool`,
`mergetool`) are refused in every mode.

A command's output is capped at 4 MiB per stream (stdout and stderr each): rex keeps the first part, throws the rest
away and says `[... N bytes of output dropped]`, so a runaway command cannot fill memory or the disk. Terminal control
codes in the output (clipboard writes, screen resets, bidi tricks) are removed before the model or your screen see them.
On Windows a command may run at most 512 processes at a time.

**Local tools or Docker guard.** The tools can run in a Docker container (the guard), which keeps them away from your
machine, or locally, directly on your machine. If Docker is not found, rex falls back to local tools and says so in
the banner; that is why every write and command asks. `/local` toggles local tools on and off (it warns when on);
`/guard start|stop|status` controls the container. To build the guard image see `docs/guard-docker.md`.

## 5. One-shot and pipes

Give the text with `-i` and rex answers once and exits, no prompt:

```
rex rt -i "Summarize README.md in three lines"
```

Pipe text in and filter the answer (the piped text is attached to the prompt):

```
git diff | rex rt -i "Write a one-line commit message for this diff"
type build.log | rex rt -i "List only the errors" | grep -i error
```

(`type` is the Windows command; on Linux use `cat`.) In a pipe nothing can ask you, so anything that would ask is
denied (exit code 3; the answer is still printed). `--non-interactive` does the same on purpose.

Useful options (all from `rex rt --help`):

| Option | Use |
|---|---|
| `-i TEXT` | The prompt for a one-shot run. |
| `-f PATH` | Read the prompt from a file (`-` = stdin). |
| `-o PATH`, `--append` | Write the answer to a file (append instead of overwrite). |
| `-m MODEL` | Choose the model, e.g. `-m opus`. |
| `--backend NAME` | Use the `[backend.NAME]` section of `rex.config`. |
| `--no-tools` | Plain chat, no tools. |
| `--session ID`, `--continue` | Keep the conversation across runs (named session, or the latest one in this folder). |
| `--cwd DIR` | Work in another folder. |
| `--timeout N` | HTTP wait per step in seconds (default 600). |
| `--shell auto`, `bash`, `powershell`, `cmd` | The shell for commands. |
| `--json`, `-q`, `-v` | JSON output, quiet, more logging. |
| `--show-config` | Print the settings in effect and where each came from, then exit. |
| `--allow-buffer N` | Size of the allow buffer. |

Exit codes: `0` ok, `1` model or runtime error, `2` usage error, `3` a tool call was denied, `130` interrupted.

## 6. Configuration

The settings file is `rex.config` in the install folder (text, INI format; lines starting with `#` are comments).
The installer creates it once from `rex.config.example` and never overwrites it; the example is refreshed on every
install, so compare them after an update. Another file can be named with `--config PATH` or `AI_REX_CONFIG`.

Main keys:

| Section / key | Meaning |
|---|---|
| `[backend]` `default = kiko` | Which backend is used when you do not choose. |
| `[backend.kiko]` `base_url`, `model` | The gateway address (default `http://127.0.0.1:4000/v1`) and the model (`sonnet`; also `haiku`, `opus`). |
| `timeout` | Seconds to wait per model step (default 600). |
| `context_window` | Model memory size in tokens; set it if rex warns that it is unknown. |
| `api_key_env` | The NAME of an environment variable that holds the key, e.g. `OPENAI_API_KEY`. |
| `[tools]` `shell`, `shell_path` | `auto`, `bash`, `powershell` or `cmd`; the installer records the shell it found. |
| `[permissions]` `allow_buffer_size` | Size of the allow buffer. |
| `[agent]` `max_steps` | Model requests per user request (default 60). |

Other backends in the example: `litellm`, `gemini`, `openrouter`, `openai`, `claude`.

**Order of precedence** (strongest first): command-line flag, environment variable, `rex.config`, built-in default.
**`rex sysinfo`**. Prints one row per value: the field, the value and where it came from. Example (Windows 11, run
from a script, so `interactive` is false and no terminal or IDE was recognised):

```
rex sysinfo: where this rex runs (hints only, never use them for a security decision)
  os.system    Windows           detected: uname
  os.release   11 (build 26200)  detected: uname
  os.distro    unknown           detected: no os-release file
  os.machine   AMD64             detected: uname
  interactive  false             detected: stdin is not a terminal
  host_app     unknown           detected: no host hint
  mode         native            detected: no container or sandbox sign
  channel      cli               declared in code
  hint         none              no wsl, ci, codespaces, flatpak or podman sign
```

`rex sysinfo --json` prints the same as JSON (`os`, `host_app`, `mode`, `hints`, `channel`, `interactive`,
`evidence`). Section 8 explains the values.

Useful variables: `AI_REX_MODEL`, `AI_REX_BACKEND`, `AI_REX_BASE_URL`, `AI_REX_PORT`, `AI_REX_TIMEOUT`,
`AI_REX_SHELL`, `AI_REX_ALLOW_BUFFER`, `AI_REX_STATE_DIR`, `AI_REX_CONFIG`. To see what is really in effect run
`rex rt --show-config`.

**Secrets.** Never write a key into `rex.config`: rex refuses keys named `api_key`, `key`, `token`, `secret` or
`password`. Put only the variable's NAME in `api_key_env`, and set the variable itself in your user environment. The
local kiko gateway needs no key.

## 7. IntelliJ and VS Code terminals

After the install and a restart (section 1), open the IDE's built-in Terminal in your project folder and run
`rex rt`. The terminal starts in the project folder, so that is the workspace. In a run window that is not a real
terminal use `rex rt -i "..."`.

Note: run rex in a project folder only if you are allowed to send that code to the configured model. When the
assistant reads a file, its content goes to the model behind the backend. If in doubt, ask first, or work in a folder
without confidential code.

## 8. Where rex runs (container)

rex (through `rexlib.container`) works out where it runs, like a web browser that tells a site whether it is a text
browser or a graphical one. The program picks how to show things from it; what it does stays the same.

| Field | Values | Meaning |
|---|---|---|
| `os` | system, release, distro, machine | The operating system; `distro` comes from `/etc/os-release` on Linux. |
| `host_app` | `intellij`, `vscode`, `windows-terminal`, `conhost`, `apple-terminal`, `iterm`, `ssh`, `tmux`, `screen`, `unknown` | The program around rex: the IDE or terminal window, a remote login, or a terminal multiplexer. |
| `mode` | `native`, `docker`, `sandbox`, `embedded` | How rex is packaged: directly on the machine, in a container (Docker, Podman, Kubernetes), in a sandbox (Flatpak, Windows Sandbox), or built into another program. |
| hints | `wsl`, `ci`, `codespaces`, `flatpak`, `podman` | Extra facts: Windows Subsystem for Linux, a CI job, GitHub Codespaces, Flatpak, Podman. |
| `channel` | `tui`, `gui`, `web`, `cli`, `embedded` | How rex talks to you: full-screen terminal, desktop window, browser, plain command line, or inside another program. |
| `interactive` | true / false | Whether stdin and stdout are a real terminal. |

**Where each value comes from (the first one that has it wins):**

1. The program itself ("declared in code"): `rex sysinfo` says `channel cli`.
2. A file `container.toml` in the install folder ("config file"). Only these keys are allowed, anything else makes
   rex ignore the whole file (shown as a `refused` row):

   ```toml
   channel = "gui"
   host_app = "vscode"
   mode = "native"
   interactive = false
   ```

3. The variable `REX_CONTAINER` ("env REX_CONTAINER"), for example `REX_CONTAINER=host_app=ssh;mode=docker`. The
   same keys; one wrong entry makes rex ignore the whole variable (a `refused` row says why).
4. Detection ("detected: ..."): environment variables such as `TERMINAL_EMULATOR=JetBrains-JediTerm` (IntelliJ),
   `TERM_PROGRAM` (VS Code, Apple Terminal, iTerm), `WT_SESSION` (Windows Terminal), `SSH_CONNECTION`, `TMUX`,
   `STY`, `WSL_DISTRO_NAME`, `CI`, `CODESPACES`; files such as `/.dockerenv`, `/run/.containerenv`,
   `/.flatpak-info`; and the names of the parent processes. Detection never uses the network, never starts another
   program and never stops rex: what it cannot tell is `unknown`.

`embedded` is never guessed: only the program that embeds rex can say it.

**Warning: these are hints only.** Whoever starts rex can set every one of these sources, so never use them to
decide what is allowed or safe.

## 9. Troubleshooting

| Symptom | What to do |
|---|---|
| `rex` is not found | You did not restart the terminal or IDE after the install, or you used `--no-path`. Restart, or run the launcher from the install folder. |
| kiko is not reachable (connection refused, `backend no` in `rex doctor`) | The gateway is not running. Start kiko, then `rex doctor` again; it must show `HTTP 200 from http://127.0.0.1:4000/health`. If it runs on another port, use `--port` or set `base_url` in `rex.config`. |
| Model not found | `/models` (or open `http://127.0.0.1:4000/v1/models`) lists what the gateway knows. Pick one with `/model NAME` or `-m NAME`, and fix `model =` in `rex.config`. |
| Permission denied | You answered `n` or Enter, or a pipe/`--non-interactive` run cannot ask (exit 3). Repeat in the interactive prompt and answer `y`. If you said `a` by mistake, use `/allow list` and `/allow remove PATH`. |
| Permission denied (secret file) | The file is on rex's secret list (`.env`, keys, tokens ...). In the normal prompt answer `y` or `a`; with `--dangerously-skip-permissions` rex refuses it unless `permissions.allow` names that exact file. See "Secret files" in section 4. |
| Git Bash missing (`shell: ... - not found`) | Install Git for Windows, or choose another shell: `--shell powershell` or `--shell cmd` for one run, or `shell = powershell` under `[tools]` in `rex.config`. Running `install.cmd` in the install folder records the shell again. |
| Wrong or unclear settings | `rex rt --show-config` shows every setting and where it came from. |

Sources: scripts/install_ai_rex.py, install.sh, uninstall.cmd, uninstall.sh, rex.config.example, runtime/ and
ai_runtime_rex/ (code), `rex help`, `rex doctor` and `rex rt --help` output of 2026-11-29; permission and tool
behaviour read from ai_runtime_rex/core/permissions and ai_runtime_rex/core/tools; `rex sysinfo` output and
rexlib/rexlib/container of 2026-11-29; the bare `rex rt` prompt from rexlib/rexlib/cli, ai_runtime_rex/rt and a
real session against kiko of 2026-11-30.
