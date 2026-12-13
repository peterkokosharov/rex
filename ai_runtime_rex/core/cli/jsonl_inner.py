# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""What a command text hands to ANOTHER interpreter, for the flags of an approval card (see ``jsonl_card``).

``shell_risks(text)`` is a best-effort scan of the raw text (it never decides what may run; it only makes a card say
more):

* ``inner``: the command starts or feeds another interpreter (``bash -c``, ``eval``, ``xargs sh``, ``cmd /c``, any
  ``powershell`` / ``pwsh`` call except ``-File``, a pipe into an interpreter, ``<<<`` / ``<(...)`` / ``source`` into
  one, ``iex`` / ``Invoke-Expression``, ``exec(`` / ``eval(`` inside ``python -c`` / ``node -e`` / ``perl -e``);
* ``encoded``: ``powershell -EncodedCommand`` or ``-EncodedArguments`` under any prefix a parser accepts (``-e``,
  ``-ec``, ``-enc``, ``-ea``, ``/enc``, quoted or not): the text cannot be read on the card;
* ``decoded_exec``: a decoder (``base64 -d``, ``xxd -r``, ``certutil -decode``, ``FromBase64String``, ``atob`` ...)
  whose output is executed (``| sh``, ``iex``, ``exec(``, ``source <(...)``, ``$var`` as a command): unreadable;
* ``downloads``: a downloader (``curl``, ``wget``, ``iwr``, ``irm``, ``Invoke-WebRequest``) whose output is executed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .jsonl_segments import INTERPRETERS, interpreter_of

_SHELL_WORD = r"(?:(?:ba|z|da|k|fi)?sh|pwsh|powershell|cmd)(?:\.exe)?"
_NESTED_RE = re.compile(
    r"(?i)(?<![\w-])" + _SHELL_WORD + r"[ \t]+(?:-[A-Za-z]*c\b|-command\b|/[ck]\b)"
    r"|(?<![\w-])eval\b|(?<![\w-])xargs\b[^\n;|&]*?\b(?:ba|z|da|k)?sh\b|%COMSPEC%[ \t]*/[ck]\b")
_POWERSHELL_RE = re.compile(r"(?i)(?<![\w-])(?:pwsh|powershell)(?:\.exe)?[\"']?(?![\w-])([^\n;|&]*)")
_PARAM_RE = re.compile(r"""(?<![\w])["']?[-/]["']?([A-Za-z]+)""")
_ENCODED_NAMES = ("encodedcommand", "encodedarguments")
_ENCODED_ALIASES = frozenset({"ec", "ea"})      # accepted by powershell although they are not prefixes
_IEX_RE = re.compile(r"(?i)(?<![\w-])(?:iex|invoke-expression)\b")
_INLINE_EXEC_RE = re.compile(
    r"(?i)(?<![\w-])(?:python[\d.]*|node|perl|ruby|php)\b[^\n]*?[ \t]-[ce]\b[^\n]*?\b(?:exec|eval|system|popen)\s*\(")
_STDIN_SOURCE_RE = re.compile(r"(?<![\w.])(?:\.|source)[ \t]+/dev/stdin\b")
_SUBST_RE = re.compile(
    r"(?i)(?:(?<![\w.])\.|(?<![\w-])source|(?<![\w-])" + _SHELL_WORD + r"|(?<![\w-])(?:python[\d.]*|perl|ruby|node))"
    r"[ \t]+(?:-[\w-]+[ \t]+)*<\(")
_HERE_STRING_RE = re.compile(r"(?i)(?<![\w-])" + _SHELL_WORD + r"\b[^\n;|&]*?<<<")
_DECODER_RE = re.compile(
    r"(?i)(?<![\w-])base64[ \t]+(?:-d\b|-D\b|--decode\b)|(?<![\w-])xxd[ \t]+(?:-[a-z]+[ \t]+)*-r\b"
    r"|openssl[ \t]+(?:enc[ \t]+)?-?base64[ \t]+(?:-A[ \t]+)?-d\b|openssl[ \t]+enc[ \t]+-d\b[^\n;|&]*base64"
    r"|certutil\b[^\n;|&]*-decode|FromBase64String|b64decode|(?<![\w.])atob\s*\("
    r"|Buffer\.from\([^)\n]*['\"]base64['\"]")
_DOWNLOAD_RE = re.compile(
    r"(?i)(?<![\w-])(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|fetch)\b")
_VAR_COMMAND_RE = re.compile(r"(?m)(?:^|[;&|(])[ \t]*\$\{?[A-Za-z_]\w*\}?[ \t]*(?:$|[;&|)])")


@dataclass
class Risks:
    inner: bool = False
    encoded: bool = False
    decoded_exec: bool = False
    downloads: bool = False


def _encoded_parameter(rest: str) -> bool:
    """True when a powershell parameter list holds a prefix of ``-EncodedCommand`` / ``-EncodedArguments``; the scan
    stops at the ``-Command`` parameter (what follows is a script, not parameters)."""
    for m in _PARAM_RE.finditer(rest):
        name = m.group(1).lower()
        if name in _ENCODED_ALIASES or any(full.startswith(name) for full in _ENCODED_NAMES):
            return True
        if "command".startswith(name) or "file".startswith(name):
            return False
    return False


def _powershell(text: str) -> tuple[bool, bool]:
    """(inner, encoded) of every powershell / pwsh call in ``text``; any call except ``-File`` is a nested shell."""
    inner = encoded = False
    for m in _POWERSHELL_RE.finditer(text):
        rest = m.group(1)
        encoded = encoded or _encoded_parameter(rest)
        names = [p.group(1).lower() for p in _PARAM_RE.finditer(rest)]
        inner = inner or not any("file".startswith(n) for n in names[:1])
    return inner, encoded


def _pipes_into_interpreter(text: str) -> bool:
    """A pipe into an interpreter or ``iex`` (``... | sh``, ``... | bash -s``, ``... | python``)."""
    for line in re.split(r"[\n;]|&&|\|\|", text):
        parts = line.split("|")
        if any(interpreter_of(p) or _IEX_RE.match(p.strip()) for p in parts[1:]):
            return True
    return False


def shell_risks(text: str) -> Risks:
    """The :class:`Risks` of a command text (see the module docstring)."""
    ps_inner, encoded = _powershell(text)
    runs = (_pipes_into_interpreter(text) or bool(_IEX_RE.search(text)) or bool(_INLINE_EXEC_RE.search(text))
            or bool(_STDIN_SOURCE_RE.search(text)) or bool(_SUBST_RE.search(text)) or bool(_HERE_STRING_RE.search(text)))
    nested = bool(_NESTED_RE.search(text)) or ps_inner
    var_exec = bool(_VAR_COMMAND_RE.search(text))
    decoded = bool(_DECODER_RE.search(text)) and (runs or nested or var_exec)
    downloads = bool(_DOWNLOAD_RE.search(text)) and (runs or nested)
    return Risks(inner=runs or nested or encoded or decoded, encoded=encoded, decoded_exec=decoded, downloads=downloads)


__all__ = ["INTERPRETERS", "Risks", "shell_risks"]
