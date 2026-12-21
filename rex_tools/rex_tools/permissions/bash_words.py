# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Word-level helpers of the bash scanner (split out of ``bash_parse.py``, SM step 14): quote masking, wrapper
stripping (``sudo``, ``env``, ``timeout`` ...) and the command texts a part runs indirectly (``sh -c``, ``xargs``,
``find -exec``). Pure stdlib, no I/O."""

from __future__ import annotations

import re

from .git_opts import config_injection, is_git, strip_git_options  # noqa: F401

def quote_mask(part: str) -> str:
    """``part`` with every quoted or escaped character replaced by ``\\x01``.

    Same length as ``part``; what is left visible is unquoted shell syntax.
    """
    out: list[str] = []
    quote = ""
    i, n = 0, len(part)
    while i < n:
        c = part[i]
        if quote:
            if c == "\\" and quote in ('"', "$'") and i + 1 < n:
                out.append("\x01\x01")
                i += 2
                continue
            if c == "'" and quote in ("'", "$'") or c == '"' and quote == '"':
                quote = ""
            out.append("\x01")
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append("\x01\x01")
            i += 2
            continue
        if part.startswith("$'", i):
            quote = "$'"
            out.append("\x01\x01")
            i += 2
            continue
        if c in "'\"":
            quote = c
            out.append("\x01")
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


MAX_NEST_DEPTH = 8
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "ash", "mksh", "fish", "csh", "tcsh"}
# Programs that run code they read from stdin or an argument.
_INTERPRETERS = _SHELLS | {
    "busybox", "python", "python2", "python3", "pypy", "pypy3", "perl", "ruby", "node", "nodejs", "deno", "bun",
    "php", "lua", "tclsh", "wish", "Rscript", "pwsh", "powershell", "osascript", "cmd", "cmd.exe",
}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")  # NOSONAR ASCII on purpose: Python's \w also matches non-ASCII
# Shell reserved words and grouping tokens (only meaningful as the first word).
_RESERVED = {"{", "}", "(", ")", "!", "if", "then", "elif", "else", "fi", "while", "until", "do",
             "done", "case", "esac", "function", "time", "coproc", "select", "[[", "]]"}
_FUNC_DEF = re.compile(r"^[\w.:-]+\(\)\{?$")
# Wrappers that run the rest of the line as a command, with the options of
# each that take a separate argument (so the argument is skipped too).
_WRAPPERS: dict[str, set[str]] = {
    "env": {"-u", "--unset", "-C", "--chdir"},
    "command": set(),
    "builtin": set(),
    "exec": {"-a"},
    "nohup": set(),
    "time": {"-f", "--format", "-o", "--output"},
    "sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir",
             "-h", "--host", "-p", "--prompt", "-r", "--role", "-t", "--type", "-U", "--other-user"},
    "doas": {"-u", "-C"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
    "chrt": {"-T", "--sched-runtime", "-P", "--sched-period", "-D", "--sched-deadline"},
    "taskset": set(),
    "setsid": set(),
    "busybox": set(),
    "watch": {"-n", "--interval", "-q", "--equexit"},
    "flock": {"-w", "--wait", "--timeout", "-E", "--conflict-exit-code", "-c", "--command"},
    "chroot": {"--userspec", "--groups"},
    "unshare": {"-S", "--setuid", "-G", "--setgid", "-R", "--root", "-w", "--wd"},
    "nsenter": {"-t", "--target", "-S", "--setuid", "-G", "--setgid"},
    "runuser": {"-u", "--user", "-g", "--group", "-G", "--supp-group", "-c", "--command"},
    # step 7c: more wrappers that run the rest of the line (deny gets stricter only)
    "toybox": set(), "strace": {"-o", "-e", "-p", "-s", "-u", "-E"}, "ltrace": {"-o", "-e", "-p", "-s", "-u"},
    "valgrind": set(), "chronic": set(), "unbuffer": set(), "firejail": set(), "bwrap": set(), "proot": set(),
    "fakeroot": set(), "torsocks": set(), "proxychains": set(), "proxychains4": set(), "dbus-run-session": set(),
    "xvfb-run": set(), "caffeinate": set(), "arch": set(),
    "systemd-run": {"-p", "--property", "-u", "--unit", "-E", "--setenv", "--uid", "--gid", "-M",
                    "--machine", "--description", "--slice", "-H", "--host", "--working-directory",
                    "--nice"},
}
# Wrappers with positional arguments before the command (timeout DURATION,
# chrt PRIORITY, taskset MASK, flock LOCKFILE, chroot NEWROOT).
_WRAPPER_POSITIONALS = {"timeout": 1, "chrt": 1, "taskset": 1, "flock": 1, "chroot": 1}
# Programs whose -c / --command option value is a shell command.
_DASH_C = {"su", "script", "runuser", "flock"}
_XARGS_ARG_OPTS = {"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a", "--max-args", "--max-procs",
                   "--delimiter", "--max-lines", "--max-chars", "--eof", "--arg-file", "--replace"}
_SHELL_ARG_OPTS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}


def _basename(word: str) -> str:
    word = word.replace("\\", "/")
    return word.rsplit("/", 1)[-1] if "/" in word.rstrip("/") else word


def _words(part: str) -> list[str]:
    """Shell words of one command part (quotes removed); whitespace split if shlex fails."""
    import shlex
    try:
        return shlex.split(part, comments=False, posix=True)
    except ValueError:
        return part.split()


def _env_split(opt: str, words: list[str], i: int) -> tuple[list[str], int] | None:
    """``env -S 'cmd args'``: the value is itself a command line. Returns (words, i) or None."""
    if opt in ("-S", "--split-string"):
        if i < len(words):
            return _words(words[i]) + words[i + 1:], 0
        return [], 0
    if opt.startswith("--split-string="):
        return _words(opt.split("=", 1)[1]) + words[i:], 0
    if opt.startswith("-S") and len(opt) > 2:
        return _words(opt[2:]) + words[i:], 0
    return None


def _skip_wrapper_options(name: str, words: list[str], i: int) -> tuple[int, tuple[list[str], int] | None]:
    """Skip the options of wrapper ``name`` from ``words[i]``: (next index, ``env -S`` restart or None)."""
    arg_opts = _WRAPPERS[name]
    n = len(words)
    while i < n and words[i].startswith("-") and words[i] != "-":
        opt = words[i]
        i += 1
        if opt == "--":
            break
        if name == "env":
            restart = _env_split(opt, words, i)
            if restart is not None:
                return i, restart
        if opt in arg_opts and "=" not in opt:
            i += 1  # option argument
    return i, None


def _strip_wrappers(words: list[str]) -> list[str]:
    """Drop leading ``NAME=value`` words, reserved words / grouping tokens and
    wrapper commands (``sudo``, ``env``, ``timeout`` ...)."""
    i, n = 0, len(words)
    while i < n:
        w = words[i]
        if _ASSIGN.match(w) or w in _RESERVED or _FUNC_DEF.match(w):
            i += 2 if w == "function" else 1  # `function NAME`: the name too
            continue
        name = _basename(w)
        if name not in _WRAPPERS:
            break
        i, restart = _skip_wrapper_options(name, words, i + 1)
        if restart is not None:
            words, i = restart
            n = len(words)
            continue
        i += _WRAPPER_POSITIONALS.get(name, 0)
    out = words[i:]
    if out and any(ch in out[0] for ch in " \t\n") and not is_git(out[0]):  # a spaced path to git.exe is no line
        out = _words(" ".join(out))  # watch 'rm -rf /': one word holding a command line
    return strip_git_options([_basename(out[0])] + out[1:]) if out else out


def _shell_c_arg(words: list[str]) -> str | None:
    """The command string of ``bash [options] -c [--] 'cmd'``, or None."""
    k, has_c = 1, False
    while k < len(words):
        w = words[k]
        if w == "--":
            k += 1
            break
        if w in _SHELL_ARG_OPTS:
            k += 2
            continue
        if w.startswith("--"):
            k += 1
            continue
        if len(w) > 1 and w[0] in "-+":
            if w[0] == "-" and "c" in w[1:]:
                has_c = True
            k += 1
            continue
        break
    if has_c and k < len(words):
        return words[k]
    return None


def _dash_c_value(words: list[str]) -> str | None:
    """Value of ``-c`` / ``--command`` (also ``-qc``, ``--command=``) anywhere in ``words``."""
    for k, w in enumerate(words[1:], 1):
        if w.startswith("--command="):
            return w.split("=", 1)[1]
        if w == "--command" or (w.startswith("-") and not w.startswith("--") and w.endswith("c")):
            return words[k + 1] if k + 1 < len(words) else None
    return None


def _cmd_c_text(words: list[str]) -> str | None:
    """``cmd /c rest`` (also ``//c``, ``/k``): the rest of the line, or None."""
    for k, w in enumerate(words[1:], 1):
        if w.lower() in ("/c", "//c", "/k", "//k"):
            return " ".join(words[k + 1:])
    return None


def _xargs_text(words: list[str]) -> str | None:
    """The command ``xargs [options]`` runs, or None."""
    k = 1
    while k < len(words) and words[k].startswith("-"):
        opt = words[k]
        k += 1
        if opt == "--":
            break
        if opt in _XARGS_ARG_OPTS:
            k += 1
    return " ".join(words[k:]) if k < len(words) else None


def _find_exec_texts(words: list[str]) -> list[str]:
    """The commands of every ``-exec`` / ``-execdir`` / ``-ok`` / ``-okdir`` of a ``find``."""
    out: list[str] = []
    k = 0
    while k < len(words):
        if words[k] in ("-exec", "-execdir", "-ok", "-okdir"):
            end = k + 1
            while end < len(words) and words[end] not in (";", "+", "\\;"):
                end += 1
            if end > k + 1:
                out.append(" ".join(words[k + 1:end]))
            k = end
        k += 1
    return out


def _inner_commands(words: list[str]) -> list[str]:
    """Command texts a part runs indirectly: ``sh -c``, ``su -c``, ``eval``,
    ``xargs``, ``find -exec``, ``cmd /c``."""
    if not words:
        return []
    head = _basename(words[0])
    text: str | None = None
    if head in _SHELLS:
        text = _shell_c_arg(words)
    elif head in _DASH_C:
        text = _dash_c_value(words)
    elif head.lower() in ("cmd", "cmd.exe"):
        text = _cmd_c_text(words)
    elif head == "eval":
        text = " ".join(words[1:])
    elif head == "xargs":
        text = _xargs_text(words)
    inner = [] if text is None else [text]
    if head == "find" or "find" in words:
        inner.extend(_find_exec_texts(words))
    return [t for t in inner if t.strip()]


def _herestring(part: str) -> str | None:
    """The word after an unquoted ``<<<``, quotes removed, or None."""
    mask = quote_mask(part)
    k = mask.find("<<<")
    if k < 0:
        return None
    rest = part[k + 3:].lstrip()
    words = _words(rest)
    return words[0] if words else None


def _reads_stdin_code(words: list[str]) -> bool:
    """An interpreter with no script/command argument (``sh``, ``python -``) or ``source /dev/stdin``."""
    if not words:
        return False
    head = _basename(words[0])
    if head in ("source", "."):
        return any(w in ("/dev/stdin", "-", "/proc/self/fd/0", "/dev/fd/0") for w in words[1:])
    if head not in _INTERPRETERS:
        return False
    args = [w for w in words[1:] if not (w.startswith("-") and w != "-")]
    return not args or args[0] in ("-", "/dev/stdin")
