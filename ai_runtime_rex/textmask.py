# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""Masking of secret-looking values in text and data (standard library only; used by the engine and by rex web).

What a UI shows (tool previews, arguments, approval cards, diffs, history, child stderr) and what a session file
keeps goes through :func:`mask_text` / :func:`mask_deep`. Covered shapes: ``NAME=value`` / ``NAME: value`` (line
start, diff marker, ``export``), ``NAME=value`` inside a line, ``"name": "value"`` (also escaped JSON and
single-quoted Python reprs), ``Authorization: <scheme> <value>``, a bare ``Bearer <token>``, ``--...key`` /
``--...token`` flags, ``<password>...</password>``-style tags, ``curl -H "X-Api-Key: ..."``, ``curl/wget -u
user:pass``, ``mysql -pPASS``, PEM private-key blocks, well-known token shapes and URL credentials. Names are judged
by :func:`is_secret_key`. A guard rail, not a guarantee.

One rule for shell text (an approval card must never hide what a command does): a masked span is ONE word - a
:data:`SHELL_VALUE` or the inside of a closed quoted string - with no shell metacharacter (``; & | < > ( ) ` $``),
whitespace, quote, backslash or newline, and no ``/..``. When a candidate span breaks the rule it is NOT masked: a
visible leak (e.g. a secret with a space) is better than a hidden command. An unclosed quote is not masked either.

Cost: every pattern is linear in the input (no nested or unbounded lazy scans); the client checks of ``-u`` and
``-p`` use sorted positions. Long text is masked in pieces of about CHUNK characters (cut after a newline, never inside a word or a PEM
block; each piece is masked with OVERLAP characters of context on both sides).
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from typing import Any, Callable

SECRET_WORDS = {
    "key", "apikey", "token", "secret", "password", "passwd", "credential", "credentials",
    "secrets", "passwords", "authorization", "auth", "pat", "cookie", "cookies", "pass", "passphrase",
}
# One-word names that end in a secret word: PGPASSWORD, MYSQLPASSWD (checked by suffix).
_SECRET_SUFFIXES = ("password", "passwd", "secret", "token", "apikey")
MASK = "***"
CHUNK = 16 * 1024
OVERLAP = 512   # characters of a masked piece that are masked again with the next piece
SHELL_META = frozenset(";&|<>()`$\n \t'\"\\")  # also whitespace, quotes, backslash (round 5)

# The shared value classes: one shell word, or one closed quoted string (escape-aware); an unclosed quote is no value.
SHELL_VALUE = r"[^\s;&|<>()`$\"'\\]+"
_DQ = r"\"(?:[^\"\\\n]|\\.)*\""
_SQ = r"'[^'\n]*'"
_VALUE = f"(?:{_DQ}|{_SQ}|{SHELL_VALUE})"
_NAME = r"[A-Za-z_][A-Za-z0-9_.-]{0,100}"

# scheme://user:pass@host or scheme://token@host -> scheme://***@host
_URL_USERINFO_RE = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,30}://)([^/@\s;&|<>()`$\"']+)@")
# NAME=value / NAME: value at a line start (also "export NAME=", a diff line's +/-/space marker): one value only.
_ASSIGN_RE = re.compile(r"(?m)^([+\- ]?[ \t]*(?:export[ \t]+)?)(" + _NAME + r")([ \t]*[=:][ \t]*)(" + _VALUE + ")")
_INLINE_RE = re.compile(r"(?<![A-Za-z0-9_./-])([A-Za-z_][A-Za-z0-9_]{0,100})=(" + _VALUE + ")")
# "name": "value" (JSON), \"name\": \"value\" (JSON inside a JSON string), 'name': 'value' (Python repr).
_JSON_PAIR_RE = re.compile(r'"(' + _NAME + r')"([ \t]*:[ \t]*)"((?:[^"\\\n]|\\.)*)"')
_ESCAPED_PAIR_RE = re.compile(r'\\"(' + _NAME + r')\\"([ \t]*:[ \t]*)\\"((?:[^"\\\n]|\\[^"\n])*)\\"')
_REPR_PAIR_RE = re.compile(r"'(" + _NAME + r")'([ \t]*:[ \t]*)'((?:[^'\\\n]|\\.)*)'")
_AUTH_HEADER_RE = re.compile(r"(?i)\b(authorization|proxy-authorization)([ \t]*[:=][ \t]*)([A-Za-z-]{1,20}[ \t]+)?("
                             + SHELL_VALUE + ")")
_BEARER_RE = re.compile(r"\b(Bearer[ \t]+)((?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,})")
_FLAG_RE = re.compile(r"(?i)(?<!\S)(--[a-z0-9-]{0,60}(?:key|token|secret|password|passwd))(=|[ \t]+)(" + _VALUE + ")")
# curl -H "Name: value" (quoted, the value runs to the closing quote) / -H Name:value (one word).
_HEADER_QUOTED_RE = re.compile(r"(?i)(?<!\S)(-H|--header)([ \t]+|=)([\"'])([A-Za-z0-9_-]{1,100})([ \t]*:[ \t]*)"
                               r"([^\"'\n]*)\3")
_HEADER_WORD_RE = re.compile(r"(?i)(?<!\S)(-H|--header)([ \t]+|=)([A-Za-z0-9_-]{1,100})(:)(" + SHELL_VALUE + ")")
_TAG_RE = re.compile(r"(?i)<([a-z_:-]{0,40}(?:password|passwd|secret|token|apikey|api_key))>([^<\n]*)</\1>")
# PEM: only base64 lines between the markers (anything else stays visible).
_PEM_RE = re.compile(r"(-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----)(\r?\n(?:[A-Za-z0-9+/=]{1,200}\r?\n){1,4000})"
                     r"(-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----)")
_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[opsur]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
                       r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"
                       r"|AIza[0-9A-Za-z_-]{35}|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{30,}"
                       r"|(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,4000})")
# -u user:pass (HTTP clients only) and -pPASS (mysql only): the client word must be in the same command.
_USERPASS_RE = re.compile(r"(?<!\S)(-u|--user)([ \t]+|=)?(?:([\"'])([^\"'\n:]{1,200}):([^\"'\n]*)\3"
                          r"|([^\s:;&|<>()`$\"']{1,200}):(" + SHELL_VALUE + "))")
_MYSQL_P_RE = re.compile(r"(?<!\S)-p(" + SHELL_VALUE + ")")
_HTTP_CLIENT_RE = re.compile(r"(?i)\b(?:curl|wget|aria2c|https?)\b")
_MYSQL_RE = re.compile(r"(?i)\bmysql\w{0,20}\b")
_COMMAND_END_RE = re.compile(r"[\n;&|]")
_BREAK_RE = re.compile(r"[\s;&|]")
_META_RE = re.compile("[" + re.escape("".join(sorted(SHELL_META))) + "]")


def is_secret_key(name: str) -> bool:
    """True for config keys whose values must never be printed.

    ``api_key``, ``apiKey``, ``auth_token``, ``client_secret``, ``github_pat``,
    ``Authorization`` and ``session_cookie`` match; ``max_tokens``,
    ``keep_recent`` and ``auth_type`` do not.
    """
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name)).lower().replace("-", "_")
    words = [w for w in snake.split("_") if w]
    if not words:
        return False
    return (words[-1] in SECRET_WORDS or "secret" in words or "password" in words
            or words[-1].endswith(_SECRET_SUFFIXES)
            or (words[-1] == "pwd" and len(words) > 1))  # MYSQL_PWD, DB_PWD; PWD alone is the working folder


def clean(span: str) -> bool:
    """True when ``span`` may be masked (the one rule of this module): it is a single word without a shell
    metacharacter, whitespace, quote or backslash (bash may split or join what a regex thinks is one quoted value),
    and it holds no ``/..`` (a path, not a secret)."""
    return not any(c in SHELL_META for c in span) and "/.." not in span


def _value(value: str) -> str:
    """MASK for a value, keeping its quotes; the value itself unchanged when it may not be masked."""
    if value[:1] in "\"'":
        return f"{value[0]}{MASK}{value[0]}" if clean(value[1:-1]) else value
    return MASK if clean(value) else value


def mask_url_credentials(text: str) -> str:
    """Hide the user:pass (or token) part of URLs inside ``text``."""
    return _URL_USERINFO_RE.sub(lambda m: m.group(1) + MASK + "@", text)


def _mask_all(value: Any) -> Any:
    """Everything under a secret key: every non-empty scalar becomes MASK."""
    if isinstance(value, dict):
        return {k: _mask_all(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_all(v) for v in value]
    return MASK if value not in (None, "") else value


def _pairs(text: str) -> str:
    def pair(quote: str) -> Callable[[re.Match[str]], str]:
        return lambda m: (f"{quote}{m.group(1)}{quote}{m.group(2)}{quote}{MASK}{quote}"
                          if is_secret_key(m.group(1)) and clean(m.group(3)) else m.group(0))
    text = _JSON_PAIR_RE.sub(pair('"'), text)
    text = _ESCAPED_PAIR_RE.sub(pair('\\"'), text)
    return _REPR_PAIR_RE.sub(pair("'"), text)


def _assignable(name: str) -> bool:
    """A secret name whose value is one word (an Authorization header is handled by ``_AUTH_HEADER_RE``, which
    keeps the scheme: ``Authorization: Bearer ***``)."""
    return is_secret_key(name) and name.lower() not in ("authorization", "proxy-authorization")


def _assignments(text: str) -> str:
    text = _ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + _value(m.group(4))
                          if _assignable(m.group(2)) else m.group(0), text)
    return _INLINE_RE.sub(lambda m: m.group(1) + "=" + _value(m.group(2))
                          if _assignable(m.group(1)) else m.group(0), text)


def _headers(text: str) -> str:
    text = _HEADER_QUOTED_RE.sub(lambda m: "".join(m.group(i) for i in range(1, 6)) + MASK + m.group(3)
                                 if is_secret_key(m.group(4)) and clean(m.group(6)) else m.group(0), text)
    return _HEADER_WORD_RE.sub(lambda m: "".join(m.group(i) for i in range(1, 5)) + MASK
                               if is_secret_key(m.group(4)) else m.group(0), text)


def _in_command_with(text: str, word: re.Pattern[str]) -> Callable[[int], bool]:
    """A test "does the command around position P (since the last newline ; & |) contain ``word`` before P?"."""
    ends = [m.start() for m in _COMMAND_END_RE.finditer(text)]
    words = [m.start() for m in word.finditer(text)]

    def test(pos: int) -> bool:
        i = bisect_left(ends, pos)
        start = ends[i - 1] + 1 if i else 0
        return bisect_left(words, start) < bisect_right(words, pos - 1)
    return test


def _userpass(text: str) -> str:
    if "-u" not in text and "--user" not in text:
        return text
    in_client = _in_command_with(text, _HTTP_CLIENT_RE)

    def sub(m: re.Match[str]) -> str:
        if not in_client(m.start()):
            return m.group(0)
        head = m.group(1) + (m.group(2) or "")
        if m.group(3):
            return f"{head}{m.group(3)}{m.group(4)}:{MASK}{m.group(3)}" if clean(m.group(5)) else m.group(0)
        return f"{head}{m.group(6)}:{MASK}"
    return _USERPASS_RE.sub(sub, text)


def _mysql(text: str) -> str:
    if "-p" not in text:
        return text
    in_mysql = _in_command_with(text, _MYSQL_RE)
    return _MYSQL_P_RE.sub(lambda m: "-p" + MASK if in_mysql(m.start()) else m.group(0), text)


def _mask_piece(text: str) -> str:
    text = _AUTH_HEADER_RE.sub(lambda m: m.group(1) + m.group(2) + (m.group(3) or "") + MASK, text)
    text = _BEARER_RE.sub(lambda m: m.group(1) + MASK, text)
    text = _pairs(text)
    text = _assignments(text)
    text = _FLAG_RE.sub(lambda m: m.group(1) + m.group(2) + _value(m.group(3)), text)
    text = _headers(text)
    text = _userpass(text)
    text = _mysql(text)
    text = _TAG_RE.sub(lambda m: f"<{m.group(1)}>{MASK}</{m.group(1)}>" if clean(m.group(2)) else m.group(0), text)
    text = _TOKEN_RE.sub(MASK, text)
    return mask_url_credentials(text)


def _cut(text: str, start: int) -> int:
    """Where the piece that starts at ``start`` ends: after a line end in its second half, else after the last
    whitespace or ; & |, else at the end of the run of other characters (a cut never splits a word)."""
    lo, hi = start + CHUNK // 2, start + CHUNK
    cut = text.rfind("\n", lo, hi)
    if cut == -1:
        cut = max(text.rfind(c, lo, hi) for c in " \t;&|")
    if cut == -1:
        m = _BREAK_RE.search(text, hi)
        cut = m.start() if m else len(text) - 1
    return cut + 1


def _mask_pem(text: str) -> str:
    """PEM blocks are masked on the WHOLE text first, so no piece cut can fall inside BEGIN..END."""
    return _PEM_RE.sub(lambda m: m.group(1) + "\n" + MASK + "\n" + m.group(3), text)


def _after_nth(text: str, n: int) -> int:
    """The index just after the ``n``-th SHELL_META character of ``text`` (0 for n = 0; -1 when there are fewer)."""
    if n == 0:
        return 0
    for i, m in enumerate(_META_RE.finditer(text), 1):
        if i == n:
            return m.end()
    return -1


def _window_start(text: str, start: int) -> int:
    """Where the left context of a piece begins: OVERLAP characters back, moved on to just after a SHELL_META."""
    w0 = max(0, start - OVERLAP)
    m = _META_RE.search(text, w0, start)
    return m.end() if m else start


def _masked_piece(text: str, start: int, cut: int) -> str | None:
    """The masked form of ``text[start:cut]``, masked with OVERLAP characters of raw text on each side so a secret
    that spans a cut is seen whole. Masking replaces only spans without SHELL_META characters, so the k-th
    SHELL_META character is the same character before and after; that maps the piece into the masked window.
    ``None`` when that invariant does not hold (the caller then masks the text in one piece)."""
    w0, w1 = _window_start(text, start), min(len(text), cut + OVERLAP)
    window = text[w0:w1]
    out = _mask_piece(window)
    n0 = len(_META_RE.findall(text, w0, start))
    n1 = n0 + len(_META_RE.findall(text, start, cut))
    if len(_META_RE.findall(out)) != len(_META_RE.findall(window)):
        return None
    i0, i1 = _after_nth(out, n0), (_after_nth(out, n1) if cut < len(text) else len(out))
    return None if i0 < 0 or i1 < 0 else out[i0:i1]


def mask_text(text: str) -> str:
    """``text`` with secret-looking values replaced by ``***`` (see the module docstring for the shapes and the rule).
    Nothing is cut off: long text is masked piece by piece. A piece ends just after a newline (else after a space or
    ``; & |``); each piece is masked together with OVERLAP characters of the text on each side and only its own part
    is kept, so a secret that spans a cut (``--api-key`` | ``value``, a header and its token) is still masked."""
    if not isinstance(text, str) or not text:
        return text
    text = _mask_pem(text)
    if len(text) <= CHUNK:
        return _mask_piece(text)
    out: list[str] = []
    start = 0
    while start < len(text):
        cut = _cut(text, start) if len(text) - start > CHUNK else len(text)
        piece = _masked_piece(text, start, cut)
        if piece is None:
            return _mask_piece(text)
        out.append(piece)
        start = cut
    return "".join(out)


def mask_deep(data: Any) -> Any:
    """A copy of ``data`` (dicts, lists, strings) with values under secret keys masked and every string through
    :func:`mask_text`."""
    if isinstance(data, dict):
        return {k: _mask_all(v) if is_secret_key(str(k)) else mask_deep(v) for k, v in data.items()}
    if isinstance(data, list):
        return [mask_deep(v) for v in data]
    if isinstance(data, str):
        return mask_text(data)
    return data
