# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Masking of secret-looking values in text and data (standard library only; used by the engine and by rex web).

What a UI shows (tool previews, arguments, diffs, history, child stderr) and what a session file keeps goes
through :func:`mask_text` / :func:`mask_deep`. Covered shapes: ``NAME=value`` / ``NAME: value`` (line start, diff
marker, ``export``), ``NAME=value`` / ``NAME="..."`` inside a line, ``"name": "value"`` (also escaped JSON and
single-quoted Python reprs), ``Authorization: <scheme> <value>``, ``--...key`` / ``--...token`` flags,
``<password>...</password>``-style tags, ``curl -H "X-Api-Key: ..."`` / ``-u user:pass``, ``mysql -pPASS``, PEM
private-key blocks, well-known token shapes (``sk-``, ``ghp_``, ``github_pat_``, ``xox?-``, ``AKIA``, ``sk_live_``,
``AIza``, JWTs) and URL credentials. Names are judged by :func:`is_secret_key`. A guard rail, not a guarantee.
"""

from __future__ import annotations

import re
from typing import Any

SECRET_WORDS = {
    "key", "apikey", "token", "secret", "password", "passwd", "credential", "credentials",
    "secrets", "passwords", "authorization", "auth", "pat", "cookie", "cookies", "pass", "passphrase",
}
# One-word names that end in a secret word: PGPASSWORD, MYSQL_PWD-like glued names (checked by suffix).
_SECRET_SUFFIXES = ("password", "passwd", "secret", "token", "apikey")
MASK = "***"

# scheme://user:pass@host or scheme://token@host -> scheme://***@host
_URL_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]+@")
_NAME = r"[A-Za-z_][A-Za-z0-9_.-]*"
# NAME=value / NAME: value at a line start (also "export NAME=", a diff line's +/-/space marker). Only the value
# is masked, never what follows it (an approval card must still show "; curl evil | sh"): a quoted value up to its
# closing quote; after "=" up to whitespace or ; & |; after ":" (YAML, headers) up to the line end or ; & |.
_ASSIGN_RE = re.compile(r"(?m)^([+\- ]?[ \t]*(?:export[ \t]+)?)(" + _NAME + r")([ \t]*)([=:])([ \t]*)"
                        r"(\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|\"']+(?:[ \t]+[^\s;&|\"']+)*)")
# NAME="..." / NAME='...' / NAME=value inside a line.
_INLINE_QUOTED_RE = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z_][A-Za-z0-9_]*)=(\"[^\"\n]*\"|'[^'\n]*')")
_INLINE_RE = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z_][A-Za-z0-9_]*)=([^\s\"',;&|]+)")
# "name": "value" (JSON), \"name\": \"value\" (JSON inside a JSON string), 'name': 'value' (Python repr).
_JSON_PAIR_RE = re.compile(r'"(' + _NAME + r')"(\s*:\s*)"((?:[^"\\]|\\.)*)"')
_ESCAPED_PAIR_RE = re.compile(r'\\"(' + _NAME + r')\\"(\s*:\s*)\\"((?:[^"\\]|\\[^"])*)\\"')
_REPR_PAIR_RE = re.compile(r"'(" + _NAME + r")'(\s*:\s*)'((?:[^'\\]|\\.)*)'")
_AUTH_HEADER_RE = re.compile(r"(?i)\b(authorization|proxy-authorization)(\s*[:=]\s*)([A-Za-z-]+\s+)?([^\s'\",;]+)")
_FLAG_RE = re.compile(r"(?i)(--[a-z0-9-]*(?:key|token|secret|password|passwd))(=|\s+)([^\s'\"]+)")
_TAG_RE = re.compile(r"(?i)<([a-z_:-]*(?:password|passwd|secret|token|apikey|api_key))>([^<]*)</\1>")
_PEM_RE = re.compile(r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)[\s\S]*?(-----END [A-Z0-9 ]*PRIVATE KEY-----)")
_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[opsur]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
                       r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"
                       r"|AIza[0-9A-Za-z_-]{35}|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{30,}"
                       r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})")
# curl -H "Name: value" / --header 'Name: value' with a secret-looking header name.
_HEADER_RE = re.compile(r"(?i)(-H|--header)(\s+|=)([\"']?)([A-Za-z0-9_-]+)(\s*:\s*)([^\"'\n]+)")
# curl / wget ... -u user:pass, -uuser:pass, --user user:pass, -u "user:pass with space" (only for HTTP clients:
# "ls -u a:b" is not a password).
_USERPASS_RE = re.compile(r"(?i)(\b(?:curl|wget|aria2c|http|https)\b[^\n]*?(?<!\S)(?:-u|--user)(?:\s+|=)?)"
                          r"(?:\"([^\":\n]+):[^\"\n]*\"|'([^':\n]+):[^'\n]*'|([^\s:\"']+):[^\s\"']+)")
# a bare "Bearer <token>" (the token has a digit; "the Bearer of news" stays)
_BEARER_RE = re.compile(r"\b(Bearer\s+)(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}")
# mysql / mysqldump / mysqladmin -pPASSWORD (the password glued to -p)
_MYSQL_RE = re.compile(r"(?i)\b(mysql\w*\b[^\n]*?\s)-p(\S+)")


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
    def pair(quote: str) -> Any:
        return lambda m: (f"{quote}{m.group(1)}{quote}{m.group(2)}{quote}{MASK}{quote}" if is_secret_key(m.group(1))
                          else m.group(0))
    text = _JSON_PAIR_RE.sub(pair('"'), text)
    text = _ESCAPED_PAIR_RE.sub(pair('\\"'), text)
    return _REPR_PAIR_RE.sub(pair("'"), text)


def _assign_value(m: re.Match[str]) -> str:
    """One _ASSIGN_RE hit: NAME, separator and quotes kept, the value masked; after "=" only the first word."""
    head, name, gap, sep, gap2, value = (m.group(i) for i in range(1, 7))
    if not is_secret_key(name):
        return m.group(0)
    if value[0] in "\"'":
        return f"{head}{name}{gap}{sep}{gap2}{value[0]}{MASK}{value[0]}"
    if sep == "=":
        word = value.split()[0]
        return f"{head}{name}{gap}{sep}{gap2}{MASK}" + value[len(word):]
    return f"{head}{name}{gap}{sep}{gap2}{MASK}"


def _assignments(text: str) -> str:
    text = _ASSIGN_RE.sub(_assign_value, text)
    text = _INLINE_QUOTED_RE.sub(lambda m: f"{m.group(1)}={m.group(2)[0]}{MASK}{m.group(2)[0]}"
                                 if is_secret_key(m.group(1)) else m.group(0), text)
    return _INLINE_RE.sub(lambda m: m.group(1) + "=" + MASK if is_secret_key(m.group(1)) and m.group(2) != MASK
                          else m.group(0), text)


def _userpass(m: re.Match[str]) -> str:
    if m.group(2) is not None:
        return f'{m.group(1)}"{m.group(2)}:{MASK}"'
    if m.group(3) is not None:
        return f"{m.group(1)}'{m.group(3)}:{MASK}'"
    return f"{m.group(1)}{m.group(4)}:{MASK}"


def mask_text(text: str) -> str:
    """``text`` with secret-looking values replaced by ``***`` (see the module docstring for the shapes)."""
    if not isinstance(text, str) or not text:
        return text
    text = _PEM_RE.sub(lambda m: m.group(1) + "\n" + MASK + "\n" + m.group(2), text)
    text = _AUTH_HEADER_RE.sub(lambda m: m.group(1) + m.group(2) + (m.group(3) or "") + MASK, text)
    text = _pairs(text)
    text = _assignments(text)
    text = _FLAG_RE.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    text = _HEADER_RE.sub(lambda m: "".join(m.group(i) for i in range(1, 6)) + MASK
                          if is_secret_key(m.group(4)) else m.group(0), text)
    text = _USERPASS_RE.sub(_userpass, text)
    text = _BEARER_RE.sub(lambda m: m.group(1) + MASK, text)
    text = _MYSQL_RE.sub(lambda m: m.group(1) + "-p" + MASK, text)
    text = _TAG_RE.sub(lambda m: f"<{m.group(1)}>{MASK}</{m.group(1)}>", text)
    text = _TOKEN_RE.sub(MASK, text)
    return mask_url_credentials(text)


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
