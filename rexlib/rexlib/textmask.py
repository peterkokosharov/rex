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

This module masks secrets only. It does NOT strip terminal escapes or control characters (that is
``rexlib.cli.console.clean``); :func:`maskable` only tells whether a span may be masked.

One rule for shell text (an approval card must never hide what a command does): a masked span is ONE word - a
:data:`SHELL_VALUE` or the inside of a closed quoted string - with no shell metacharacter (``; & | < > ( ) ` $``),
whitespace, quote, backslash or newline, and no ``/..``. When a candidate span breaks the rule it is NOT masked: a
visible leak (e.g. a secret with a space) is better than a hidden command. An unclosed quote is not masked either.

Cost: every pattern is linear in the input (no nested or unbounded lazy scans); the client checks of ``-u`` and
``-p`` use sorted positions. The whole text is masked in one pass: no pieces, no cuts.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from typing import Any, Callable

SECRET_WORDS = frozenset({
    "key", "apikey", "token", "secret", "password", "passwd", "credential", "credentials",
    "secrets", "passwords", "authorization", "auth", "pat", "cookie", "cookies", "pass", "passphrase",
})
# One-word names that end in a secret word: PGPASSWORD, MYSQLPASSWD (checked by suffix).
_SECRET_SUFFIXES = ("password", "passwd", "secret", "token", "apikey")
MASK = "***"
MAX_MASK_CHARS = 8 * 1024 * 1024   # display masking works on at most this much text (bounded work)
CUT_MARK = "... (truncated)"
SHELL_META = frozenset(";&|<>()`$\n \t'\"\\")  # also whitespace, quotes, backslash (round 5)
_SPAN_META = SHELL_META - {" "}   # a masked quoted value may hold spaces (round 8); the other characters still stop it

# The shared value classes: one shell word, or one closed quoted string (escape-aware); an unclosed quote is no value.
SHELL_VALUE = r"[^\s;&|<>()`$\"'\\]+"
_DQ = r"\"(?:[^\"\\\n]|\\.)*\""
_SQ = r"'[^'\n]*'"
_VALUE = f"(?:{_DQ}|{_SQ}|{SHELL_VALUE})"
_NAME = r"[A-Za-z_][A-Za-z0-9_.-]{0,100}"

# scheme://user:pass@host or scheme://token@host -> scheme://***@host
_URL_USERINFO_RE = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,30}://)([^/@\s;&|<>()`$\"']+)@")
# PowerShell: $env:NAME = 'value' / $name = "value"
_PS_ASSIGN_RE = re.compile(r"(\$(?:env:)?)(" + _NAME + r")([ \t]*=[ \t]*)(" + _VALUE + ")")
# XML app settings: <add key="Password" value="X"/> (also name="...")
_XML_SETTING_RE = re.compile(r"(?i)(\b(?:key|name)=([\"'])(" + _NAME + r")\2[ \t]+value=)([\"'])([^\"'\n]*)\4")
_XML_SETTING_REV_RE = re.compile(r"(?i)(\bvalue=)([\"'])([^\"'\n]*)\2([ \t]+(?:key|name)=([\"'])(" + _NAME + r")\5)")
# NAME=value / NAME: value at a line start (also "export NAME=", a diff line's +/-/space marker): one value only.
_ASSIGN_RE = re.compile(r"(?m)^([+\- ]?[ \t]*(?:export[ \t]+)?)(" + _NAME + r")([ \t]*[=:][ \t]*)(" + _VALUE + ")")
_INLINE_RE = re.compile(r"(?<![A-Za-z0-9_./-])([A-Za-z_][A-Za-z0-9_]{0,100})=(" + _VALUE + r")(?![ \t]+value=)")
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
_PEM_SEP = r"(?:\r?\n|\\n)"   # a line end, or the two characters backslash-n (a PEM block inside a JSON string)
_PEM_RE = re.compile(r"(-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----)(" + _PEM_SEP + r")(?:[ \t]{0,20}[A-Za-z0-9+/=]{1,200}[ \t]{0,20}"
                     + _PEM_SEP + r"){1,4000}[ \t]{0,20}(-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----)")
_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[opsur]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
                       r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"
                       r"|AIza[0-9A-Za-z_-]{35}|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{30,}"
                       r"|(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,4000})")
# -u user:pass (HTTP clients only) and -pPASS (mysql only): the client word must be in the same command.
_USERPASS_RE = re.compile(r"(?<!\S)(-u|--user)([ \t]+|=)?(?:([\"'])([^\"'\n:]{1,200}):([^\"'\n]*)\3"
                          r"|([^\s:;&|<>()`$\"']{1,200}):(" + SHELL_VALUE + "))")
_MYSQL_P_RE = re.compile(r"(?<!\S)-p(" + SHELL_VALUE + ")")
_HTTP_CLIENT_RE = re.compile(r"(?i)\b(?:curl|wget|aria2c|https?)\b")
_SPACED_P_CLIENT_RE = re.compile(r"(?i)\bsshpass\b|\b(?:docker|podman|nerdctl|buildah|skopeo)[ \t]+login\b")
_SPACED_P_RE = re.compile(r"(?<!\S)(-p)([ \t]*=?[ \t]*)(" + _VALUE + ")")
_MYSQL_RE = re.compile(r"(?i)\bmysql\w{0,20}\b")
_COMMAND_END_RE = re.compile(r"[\n;&|]")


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


def maskable(span: str) -> bool:
    """True when ``span`` may be masked (the one rule of this module): it is a single word without a shell
    metacharacter, whitespace, quote or backslash (bash may split or join what a regex thinks is one quoted value),
    and it holds no ``/..`` (a path, not a secret)."""
    return not any(c in _SPAN_META for c in span) and "/.." not in span


def _value(value: str) -> str:
    """MASK for a value, keeping its quotes; the value itself unchanged when it may not be masked."""
    if value[:1] in "\"'":
        return f"{value[0]}{MASK}{value[0]}" if maskable(value[1:-1]) else value
    return MASK if maskable(value) else value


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


_JSON_ESCAPE_RE = re.compile(r"\\(?:[\"\\/bfnrt]|u[0-9a-fA-F]{4})")


def _pairs(text: str) -> str:
    def pair(quote: str, spaced: bool = True) -> Callable[[re.Match[str]], str]:
        # JSON escapes (\n, \", \u00e9) inside the value are part of the value, not shell syntax
        return lambda m: (f"{quote}{m.group(1)}{quote}{m.group(2)}{quote}{MASK}{quote}"
                          if is_secret_key(m.group(1)) and maskable(_JSON_ESCAPE_RE.sub("", m.group(3)))
                          and (spaced or " " not in m.group(3)) else m.group(0))
    text = _JSON_PAIR_RE.sub(pair('"'), text)
    text = _ESCAPED_PAIR_RE.sub(pair('\\"', spaced=False), text)
    return _REPR_PAIR_RE.sub(pair("'"), text)


def _assignable(name: str) -> bool:
    """A secret name whose value is one word (an Authorization header is handled by ``_AUTH_HEADER_RE``, which
    keeps the scheme: ``Authorization: Bearer ***``)."""
    return is_secret_key(name) and name.lower() not in ("authorization", "proxy-authorization")


def _assignments(text: str) -> str:
    text = _ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + _value(m.group(4))
                          if _assignable(m.group(2)) else m.group(0), text)
    return _INLINE_RE.sub(lambda m: m.group(1) + "=" + _value(m.group(2))
                          if _assignable(m.group(1)) and not _xml_attribute(m) else m.group(0), text)


def _xml_attribute(m: re.Match[str]) -> bool:
    """``key="Name"`` / ``name="Name"`` inside an XML tag names a setting; its value is not a secret (the setting's
    ``value`` is masked by the XML rules)."""
    if m.group(1).lower() not in ("key", "name"):
        return False
    head = m.string[max(0, m.start() - 300):m.start()]
    return head.rfind("<") > head.rfind(">")


def _headers(text: str) -> str:
    text = _HEADER_QUOTED_RE.sub(lambda m: "".join(m.group(i) for i in range(1, 6)) + MASK + m.group(3)
                                 if is_secret_key(m.group(4)) and maskable(m.group(6)) else m.group(0), text)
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
            return f"{head}{m.group(3)}{m.group(4)}:{MASK}{m.group(3)}" if maskable(m.group(5)) else m.group(0)
        return f"{head}{m.group(6)}:{MASK}"
    return _USERPASS_RE.sub(sub, text)


def _mysql(text: str) -> str:
    if "-p" not in text:
        return text
    in_mysql = _in_command_with(text, _MYSQL_RE)
    return _MYSQL_P_RE.sub(lambda m: "-p" + MASK if in_mysql(m.start()) else m.group(0), text)


def _spaced_p(text: str) -> str:
    """``sshpass -p X`` / ``-pX`` and ``docker|podman|nerdctl login -p X`` (a password as the next word)."""
    if "-p" not in text:
        return text
    in_client = _in_command_with(text, _SPACED_P_CLIENT_RE)
    return _SPACED_P_RE.sub(lambda m: m.group(1) + m.group(2) + _value(m.group(3)) if in_client(m.start())
                            else m.group(0), text)


_MASK_TAIL_RE = re.compile(r"\*\*\*[A-Za-z0-9_-]{16,}")
MAX_PASSES = 6


def _mask_piece(text: str) -> str:
    text = _AUTH_HEADER_RE.sub(lambda m: m.group(1) + m.group(2) + (m.group(3) or "") + MASK, text)
    text = _BEARER_RE.sub(lambda m: m.group(1) + MASK, text)
    text = _pairs(text)
    text = _XML_SETTING_RE.sub(lambda m: m.group(1) + m.group(4) + MASK + m.group(4)
                               if is_secret_key(m.group(3)) and maskable(m.group(5)) else m.group(0), text)
    text = _XML_SETTING_REV_RE.sub(lambda m: m.group(1) + m.group(2) + MASK + m.group(2) + m.group(4)
                                   if is_secret_key(m.group(6)) and maskable(m.group(3)) else m.group(0), text)
    text = _PS_ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + _value(m.group(4))
                             if _assignable(m.group(2)) else m.group(0), text)
    text = _assignments(text)
    text = _FLAG_RE.sub(lambda m: m.group(1) + m.group(2) + _value(m.group(3)), text)
    text = _headers(text)
    text = _userpass(text)
    text = _mysql(text)
    text = _spaced_p(text)
    text = _TAG_RE.sub(lambda m: f"<{m.group(1)}>{MASK}</{m.group(1)}>" if maskable(m.group(2)) else m.group(0), text)
    text = _TOKEN_RE.sub(MASK, text)
    text = _MASK_TAIL_RE.sub(MASK, text)    # the rest of a token that was glued to the masked one
    return mask_url_credentials(text)


def _pem(m: re.Match[str]) -> str:
    return m.group(1) + m.group(2) + MASK + m.group(2) + m.group(3)


def mask_text(text: str) -> str:
    """``text`` with secret-looking values replaced by ``***`` (see the module docstring for the shapes and the rule).
    The whole text is masked in one go (every pattern is linear, repeated until nothing changes, at most MAX_PASSES
    times), so no cut can leak a secret or change the text around it, and ``mask_text(mask_text(x)) == mask_text(x)``.
    Text without a secret shape comes back unchanged, with one exception: a ``***`` directly followed by 16 or more
    token characters (the leftover of a token glued to a masked one) is cut down to ``***``."""
    if not isinstance(text, str) or not text:
        return text
    text = _PEM_RE.sub(_pem, text)
    for _ in range(MAX_PASSES):       # repeat until nothing changes: masking is idempotent, adjacent secrets go too
        masked = _mask_piece(text)
        if masked == text:
            break
        text = masked
    return text


def mask_bounded(text: str) -> str:
    """For text that will be CUT for a display: mask the FULL text first (so a secret that straddles the later cut
    is masked), then the caller cuts. Over MAX_MASK_CHARS only the first MAX_MASK_CHARS are masked and the rest is
    dropped with a cut marker."""
    if not isinstance(text, str) or len(text) <= MAX_MASK_CHARS:
        return mask_text(text)
    return mask_text(text[:MAX_MASK_CHARS]) + "\n" + CUT_MARK


def mask_deep(data: Any, bound: bool = False) -> Any:
    """A copy of ``data`` (dicts, lists, strings) with values under secret keys masked and every string through
    :func:`mask_text` (``bound``: :func:`mask_bounded`, for values that are cut for a display)."""
    if isinstance(data, dict):
        return {k: _mask_all(v) if is_secret_key(str(k)) else mask_deep(v, bound) for k, v in data.items()}
    if isinstance(data, list):
        return [mask_deep(v, bound) for v in data]
    if isinstance(data, str):
        return mask_bounded(data) if bound else mask_text(data)
    return data
