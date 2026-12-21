# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
r"""Lexing of the three command dialects and the Windows-only forms (security step 7c, see ``cmd_norm``).

Every dialect is lexed on every OS (a command text is data; the gate does not know which shell runs it): POSIX
``\ '' "" $''``, cmd ``^ ""``, PowerShell ``` ` '' "" ``` (pure text, no I/O). Nothing here decides anything.
"""

from __future__ import annotations

import base64
import binascii
import re

Word = tuple[str, str]  # (text with quotes and escapes removed, raw source text)

_DQ_ESC = {"posix": "\\", "cmd": "", "ps": "`"}
_ESC = {"posix": "\\", "cmd": "^", "ps": "`"}
_SEPS = {"posix": ";&|\n", "cmd": "&|\n", "ps": ";|\n"}
_BRACKETS = {"posix": "(){}", "cmd": "()", "ps": "(){}"}
_SUBPRE = {"posix": "$<>", "cmd": "$", "ps": "$@"}  # a "(" after one of these opens a substitution
_ANSI = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|[0-7]{1,3}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|.)", re.S)
_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
_ENV = re.compile(r"%(systemroot|windir|comspec|systemdrive)%|\$env:(systemroot|windir|comspec)", re.I)
_ENV_VALUE = {"systemroot": "C:\\Windows", "windir": "C:\\Windows", "systemdrive": "C:",
              "comspec": "C:\\Windows\\System32\\cmd.exe"}
PS_ALIASES = {"kill": "stop-process", "spps": "stop-process", "saps": "start-process", "start": "start-process",
              "iex": "invoke-expression", "iwmi": "invoke-wmimethod", "icim": "invoke-cimmethod"}
_PS_SKIP = {"&", ".", "if", "elseif", "else", "do", "try", "finally"}
_CMD_COMPARE = {"==", "equ", "neq", "lss", "leq", "gtr", "geq"}
_SP_VALUE = ("-argumentlist", "-args", "-workingdirectory", "-verb", "-filepath", "-credential", "-windowstyle",
             "-redirectstandardinput", "-redirectstandardoutput", "-redirectstandarderror")
_SSH_VALUE = set("bcDEeFIiJLlmOopPQRSWw")
_REDIR_PRE = re.compile(r"[\d<>&]*")
_SSH_LOCAL = re.compile(r"\s*(?:proxycommand|localcommand)\s*[= ]\s*(.*)", re.I | re.S)


def _ansi_one(m: re.Match[str]) -> str:
    s = m.group(1)
    try:
        if s[0] in "xuU" and len(s) > 1:
            return chr(int(s[1:], 16))
        if s[0] in "01234567":
            return chr(int(s, 8))
    except (ValueError, OverflowError):
        return "\ufffd"  # beyond U+10FFFF
    return _SIMPLE.get(s, s)


def _end(text: str, i: int, fam: str, q: str, esc: str) -> int:
    """Index after the ``q``-quoted string opened at ``i`` (end of text if unclosed); ``esc`` escapes, PowerShell doubles."""
    j, n = i + 1, len(text)
    while j < n:
        if esc and text[j] == esc:
            j += 2
        elif text[j] == q and fam == "ps" and text[j + 1:j + 2] == q:
            j += 2
        elif text[j] == q:
            return j + 1
        else:
            j += 1
    return n


def span(text: str, i: int, fam: str) -> int:
    """End of the quoted or escaped unit that starts at ``i``; ``i`` itself when none starts there."""
    c = text[i]
    if c == _ESC[fam]:
        return min(i + 2, len(text))
    if c == '"' or (c == "'" and fam != "cmd"):
        return _end(text, i, fam, c, _DQ_ESC[fam] if c == '"' else "")
    if fam == "posix" and c == "$" and text[i + 1:i + 2] in ("'", '"'):
        return _end(text, i + 1, fam, text[i + 1], "\\")
    return i


def _unquote(unit: str, fam: str) -> str:
    if unit[0] == _ESC[fam]:
        return unit[1:]
    ansi = unit.startswith("$'")
    unit = unit[1:] if unit[0] == "$" else unit
    q = unit[0]
    body = unit[1:-1] if len(unit) > 1 and unit[-1] == q else unit[1:]
    if ansi:
        return _ANSI.sub(_ansi_one, body)
    if q == "'":
        return body.replace("''", "'") if fam == "ps" else body
    if fam == "posix":
        return re.sub(r'\\([$`"\\\n])', r"\1", body)
    return re.sub("`(.)", r"\1", body, flags=re.S).replace('""', '"') if fam == "ps" else body


def lex(part: str, fam: str) -> list[Word]:
    """Words of one command part: (clean text, raw text). Never raises; an open quote runs to the end."""
    words: list[Word] = []
    cur: list[str] = []
    ws, i, n = -1, 0, len(part)
    while i < n:
        c = part[i]
        if c.isspace():
            if ws >= 0:
                words.append(("".join(cur), part[ws:i]))
                cur, ws = [], -1
            i += 1
            continue
        if (c in "<>" or (c == "&" and part[i + 1:i + 2] == ">")) and ws >= 0 and not _REDIR_PRE.fullmatch(part[ws:i]):
            words.append(("".join(cur), part[ws:i]))  # a glued redirection starts a new word (``reboot>x``)
            cur, ws = [], -1
        ws = i if ws < 0 else ws
        j = span(part, i, fam)
        cur.append(_unquote(part[i:j], fam) if j > i else c)
        i = max(j, i + 1)
    if ws >= 0:
        words.append(("".join(cur), part[ws:]))
    return words


def _opens_substitution(text: str, i: int, fam: str) -> str:
    """The closing bracket if a ``$(``, ``${`` or similar substitution opens at ``i``, else ""."""
    prev = text[i - 1:i]
    if text[i] == "(" and prev and prev in _SUBPRE[fam]:
        return ")"
    return "}" if text[i] == "{" and prev == "$" else ""


def _separator(text: str, i: int, fam: str) -> tuple[str, int]:
    """(separator, its length) if a separator or bracket stands at ``i``, else ("", 0)."""
    c, nxt = text[i], text[i + 1:i + 2]
    if c == "&" and (text[i - 1:i] in ("<", ">") or nxt == ">"):
        return "", 0  # 2>&1, &>
    if c not in _SEPS[fam] and c not in _BRACKETS[fam]:
        return "", 0
    if c in "&|" and (nxt == c or (c == "|" and nxt == "&")):
        return ("|" if nxt == "&" else c * 2), 2
    return c, 1


def split_parts(text: str, fam: str) -> list[tuple[str, str]]:
    """Split on the dialect's separators outside quotes and substitutions: [(part, separator after it)].

    The separator is ``|`` for a single pipe, else ``;``, ``&``, ``&&``, ``||``, a newline or a bracket."""
    parts: list[tuple[str, str]] = []
    start = i = depth = 0
    close = ")"
    n = len(text)
    while i < n:
        c = text[i]
        sep, width = ("", 0)
        if depth:
            depth += (c == {")": "(", "}": "{"}[close]) - (c == close)
        elif c == "`" and fam == "posix":
            i = n if text.find("`", i + 1) < 0 else text.find("`", i + 1)
        elif span(text, i, fam) > i:
            i = span(text, i, fam) - 1
        elif _opens_substitution(text, i, fam):
            close, depth = _opens_substitution(text, i, fam), 1
        else:
            sep, width = _separator(text, i, fam)
        if width:
            parts.append((text[start:i], sep))
            start = i = i + width
        else:
            i += 1
    parts.append((text[start:], ""))
    return parts


def expand_env(word: str) -> str:
    """``%SystemRoot%``, ``%windir%``, ``%ComSpec%``, ``%SystemDrive%`` (and ``$env:`` forms) expanded."""
    return _ENV.sub(lambda m: _ENV_VALUE[(m.group(1) or m.group(2)).lower()], word)


def clean_head(word: str) -> str:
    """Command name of a word: ``%SystemRoot%`` expanded, basename on both separators, case folded, no extension."""
    word = expand_env(word).lstrip("@")
    word = word[4:] if word.startswith("\\\\?\\") else word
    name = re.split(r"[\\/]", word.rstrip("\\/"))[-1].casefold().rstrip(". ")
    for ext in (".exe", ".com", ".bat", ".cmd"):
        if name.endswith(ext):
            return name[:-len(ext)]
    return name


def decode_encoded(b64: str) -> str | None:
    """Text of a PowerShell ``-EncodedCommand`` value (base64 of UTF-16LE), or None when it is not one."""
    try:
        text = base64.b64decode(b64 + "=" * (-len(b64) % 4), validate=True).decode("utf-16-le")
    except (binascii.Error, ValueError):
        return None
    return text if text.replace("\r", "").replace("\n", "").replace("\t", "").isprintable() else None


def powershell_inner(args: list[str]) -> tuple[list[str], list[str]]:
    """(command texts, opaque reasons) of ``powershell|pwsh`` arguments: -Command, -EncodedCommand, -File."""
    for k, a in enumerate(args):
        m = re.match(r"^(?:--|-|/)([A-Za-z]+)(?:[:=](.*))?$", a, re.S)
        if not m:
            continue
        name, val = m.group(1).lower(), m.group(2)
        rest = " ".join(([val] if val is not None else []) + args[k + 1:]).strip()
        if name == "ec" or "encodedcommand".startswith(name) and name[0] == "e":
            text = decode_encoded(rest.split(" ")[0]) if rest else None
            return ([text], []) if text is not None else ([], ["encoded command not decodable"])
        if "command".startswith(name):
            return ([], ["powershell command from stdin"]) if rest in ("", "-") else ([rest], [])
        if "file".startswith(name):
            return [], ["powershell script file"]
    return [], []


def cmd_inner(args: list[str]) -> str | None:
    """The command line of ``cmd /c|/k|/r ...`` (also ``//c``, ``/cCOMMAND``, glued ``/q/c``, ``/c/s``), or None."""
    for k, a in enumerate(args):
        pieces = (a[1:] if a.startswith("//") else a).split("/")[1:] if a.startswith("/") else []
        j = next((n for n, p in enumerate(pieces) if p[:1].lower() in ("c", "k", "r")), None)
        if j is not None:
            text = " ".join(["/".join([pieces[j][1:], *pieces[j + 1:]]) if j + 1 < len(pieces) else pieces[j][1:]]
                            + args[k + 1:])
            return re.sub(r"^(?:\s*/[A-Za-z](?=\s|/|$))+", "", text).strip()
    return None


def wsl_text(args: list[str]) -> str:
    k = 0
    while k < len(args) and args[k].startswith("-") and args[k] != "--":
        k += 2 if args[k] in ("-d", "--distribution", "-u", "--user", "--cd") else 1
    return " ".join(args[k + (1 if args[k:k + 1] == ["--"] else 0):])


def ssh_texts(args: list[str], scp: bool = False) -> list[str]:
    """Command lines ``ssh [options] host [command]`` runs: the local ProxyCommand / LocalCommand option values and
    the remote command (``scp``/``sftp``: only the option values; their operands are not a command)."""
    texts: list[str] = []
    k, n, host = 0, len(args), scp
    while k < n:
        a = args[k]
        if a == "--":
            k += 1 if host else 2
            break
        if not a.startswith("-") or a == "-":
            if host and not scp:
                break
            host, k = True, k + 1
            continue
        j = next((x for x in range(1, len(a)) if a[x] in _SSH_VALUE), 0)
        val = a[j + 1:] or (args[k + 1] if k + 1 < n else "")
        k += 1 + (1 if j and not a[j + 1:] else 0)
        m = _SSH_LOCAL.match(val) if j and a[j] == "o" else None
        texts += [m.group(1)] if m else []
    return texts + ([] if scp else [" ".join(args[k:])])


def schtasks_text(args: list[str]) -> str:
    low = [a.lower() for a in args]
    return args[low.index("/tr") + 1] if "/tr" in low and low.index("/tr") + 1 < len(args) else ""


def start_process_text(args: list[str]) -> str:
    """``Start-Process FILE ARGS``: the command line it starts (target plus -ArgumentList)."""
    opts: dict[str, str] = {}
    pos: list[str] = []
    k = 0
    while k < len(args):
        name, sep, val = args[k].partition(":")
        low = name.casefold()
        k += 1
        if not low.startswith("-"):
            pos.append(args[k - 1])
            continue
        full = next((v for v in _SP_VALUE if v == low or (len(low) > 2 and v.startswith(low))), "")
        if full and not sep and k < len(args):
            val, k = args[k], k + 1
        opts[full or low] = val
    target = opts.get("-filepath") or (pos.pop(0) if pos else "")
    extra = opts.get("-argumentlist", opts.get("-args", ""))
    return f"{target} {extra} {' '.join(pos)}".replace(",", " ")


def _skip_if(ws: list[Word], i: int) -> int:
    i += 1 if ws[i:i + 1] and ws[i][0].lower() == "/i" else 0
    i += 1 if ws[i:i + 1] and ws[i][0].lower() == "not" else 0
    if ws[i:i + 1] and ws[i][0].lower() in ("exist", "defined", "errorlevel", "cmdextversion"):
        return i + 2
    if ws[i + 1:i + 2] and ws[i + 1][0].lower() in _CMD_COMPARE:
        return i + 3
    return i + 1


def _skip_start(ws: list[Word], i: int) -> int:
    titled = False
    while i < len(ws):
        w = ws[i][0]
        if w.startswith("/"):
            i += 2 if w.lower() in ("/d", "/affinity", "/node") else 1
        elif not titled and ws[i][1].startswith('"') and i + 1 < len(ws):
            titled, i = True, i + 1
        else:
            break
    return i


def cmd_skip(ws: list[Word]) -> int:
    """Index of the real command after cmd.exe keywords (``call``, ``start ...``, ``if ...``, ``for ... do``)."""
    i = 0
    while i < len(ws):
        w = ws[i][0].lower().lstrip("@")
        if w in ("", "call", "else", "do", "not"):
            i += 1
        elif w == "if":
            i = _skip_if(ws, i + 1)
        elif w == "start":
            i = _skip_start(ws, i + 1)
        elif w == "for":
            i = next((k + 1 for k in range(i, len(ws)) if ws[k][0].lower() == "do"), len(ws))
        else:
            break
    return i


def ps_skip(ws: list[Word]) -> tuple[int, bool]:
    """(index of the real command, a call operator ``&`` or ``.`` was skipped) for PowerShell."""
    i, called = 0, False
    while i < len(ws) and ws[i][0].lower() in _PS_SKIP:
        called = called or ws[i][0] in ("&", ".")
        i += 1
    return i, called
