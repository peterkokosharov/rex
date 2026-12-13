# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Visible badges for characters a card could use to deceive (see ``jsonl_card``).

``reveal(text, strict)`` replaces a character by a badge ``⟦U+XXXX⟧`` when it is
* invisible, format, bidi, filler, private-use, surrogate, a line / paragraph separator or a non-ASCII space, or a
  right-to-left letter (bidi class R / AL) - on every card;
and, with ``strict`` (a raw card of a command):
* a character that NFKC changes (full-width ``ｒｍ``, U+2024 one-dot leader, ...) or a slash / hyphen look-alike
  that NFKC keeps (U+2215, U+2044, U+2010-2013, U+2212);
* a non-ASCII character in a URL host, an e-mail domain or a ``name.tld`` host with a well-known TLD;
* a non-ASCII letter of a token (split on whitespace, shell metacharacters and ``. / : = , @`` ...) that mixes
  scripts, ASCII letters counting as Latin (``gіthub``, ``rм``);
* every letter of a command name (first word of a pipeline segment) that is written only with Cyrillic / Greek
  letters that have a Latin look-alike (``сор``, ``ΑΒ``): its skeleton is pure ASCII.
Other whole-script words (Bulgarian text, a Greek word) are shown as they are.
"""

from __future__ import annotations

import re
import unicodedata

BADGE = "⟦U+"
# Invisible although not Cf: combining grapheme joiner, Hangul fillers, braille blank, variation selectors, tags.
_INVISIBLE = frozenset({0x034F, 0x115F, 0x1160, 0x3164, 0x2800}) | set(range(0xFE00, 0xFE10)) | set(
    range(0xE0000, 0xE0080))
# Cyrillic and Greek letters that look like a Latin one (a confusables skeleton, kept short on purpose).
_LOOKALIKE = frozenset(
    "асеорхуіјѕԁԛԝһӏкмнтв" "АВСЕНІЈКМОРЅТХУ"
    "αβεικνορτυχ" "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ")
# Look-alikes that NFKC leaves alone: slashes (U+2215 division, U+2044 fraction, U+2216, U+29F8) and hyphens
# (U+2010-2013, U+2212 minus).
_PUNCT_LOOKALIKE = frozenset({0x2215, 0x2044, 0x2216, 0x29F8, 0x2010, 0x2011, 0x2012, 0x2013, 0x2212})
_HOST_CHARS = r"[^\s;&|<>()'\"`$\\/@:=,]"
_TLDS = ("com|net|org|io|co|app|dev|info|biz|xyz|online|site|top|me|us|uk|de|fr|ru|cn|eu|ai|cloud|tech|shop|store|"
         "bank|pay|mail|live|tv|cc|ws|to|ly|gg|sh|su|ua|bg|at|ch|nl|it|es|jp|kr|in|br")
_HOST_SPANS = (
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://(?:[^/\s?#@'\"<>]*@)?([^/\s?#:'\"<>]*)"),        # URL host
    re.compile(r"[^\s@'\"<>:/;|&()]+@([^\s/'\"<>;|&:()?#]+)"),                                # e-mail domain
    re.compile(r"(?<!" + _HOST_CHARS + r")(" + _HOST_CHARS + r"+\.(?i:" + _TLDS + r"))(?!" + _HOST_CHARS + r")"),
)
_TOKEN_RE = re.compile(r"[^\s;&|<>()`$'\"\\=,:/@.{}\[\]!*?~+-]+")
_NAME_RE = re.compile(r"([;&|\n(`]+)|(\s+)|([^\s;&|(`]+)")


def _hidden(ch: str) -> bool:
    """Invisible, format, bidi, filler and odd-space characters, and right-to-left letters (every card)."""
    if ch in "\n\t" or " " <= ch < "\x7f":
        return False
    cat = unicodedata.category(ch)
    return (cat in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs") or (cat == "Zs" and ch != " ") or ord(ch) in _INVISIBLE
            or unicodedata.bidirectional(ch) in ("R", "AL"))


def _script(ch: str) -> str:
    """The script of a letter: ``LATIN`` for ASCII letters, else the first word of its Unicode name."""
    if ch.isascii():
        return "LATIN"
    try:
        return unicodedata.name(ch).split()[0]
    except ValueError:
        return "UNKNOWN"


def _mixed_script_spans(text: str) -> list[tuple[int, int]]:
    """Spans of the tokens whose letters come from more than one script (ASCII letters count as Latin)."""
    spans = []
    for m in _TOKEN_RE.finditer(text):
        word = m.group(0)
        if not word.isascii() and len({_script(c) for c in word if c.isalpha()}) > 1:
            spans.append((m.start(), m.end()))
    return spans


def _host_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for rx in _HOST_SPANS:
        spans.extend(m.span(1) for m in rx.finditer(text))
    return spans


def command_name_spans(text: str) -> list[tuple[int, int]]:
    """Spans of the first word of every pipeline segment (after start, ``; & | ( ` `` or a newline)."""
    spans, at_start = [], True
    for m in _NAME_RE.finditer(text):
        if m.group(1):
            at_start = True
        elif m.group(3):
            if at_start:
                spans.append(m.span(3))
            at_start = False
    return spans


def nonascii_command_name(text: str) -> bool:
    """True when a command name (first word of a pipeline segment) of ``text`` holds a non-ASCII character."""
    return not text.isascii() and any(not text[a:b].isascii() for a, b in command_name_spans(text))


def _lookalike_name(word: str) -> bool:
    letters = [c for c in word if c.isalpha()]
    return bool(letters) and not word.isascii() and all(c.isascii() or c in _LOOKALIKE for c in letters)


def _strict_marks(text: str) -> list[bool]:
    """Which characters a raw card badges beyond the always-hidden ones (see the module docstring)."""
    marks = [not ch.isascii() and (unicodedata.normalize("NFKC", ch) != ch or ord(ch) in _PUNCT_LOOKALIKE)
             for ch in text]
    spans = _mixed_script_spans(text) + _host_spans(text) + [
        (a, b) for a, b in command_name_spans(text) if _lookalike_name(text[a:b])]
    for a, b in spans:
        for i in range(a, b):
            marks[i] = marks[i] or not text[i].isascii()
    return marks


def reveal(text: str, strict: bool = False) -> tuple[str, bool]:
    """``text`` with every hidden character replaced by a badge ``⟦U+XXXX⟧``; True when something was replaced.
    A ``\r`` that ends a ``\r\n`` stays; a lone ``\r`` becomes a badge. ``strict``: see the module docstring."""
    marks = _strict_marks(text) if strict and not text.isascii() else [False] * len(text)
    out: list[str] = []
    found = False
    for i, ch in enumerate(text):
        if ch == "\r" and text[i + 1:i + 2] == "\n":
            out.append(ch)
        elif _hidden(ch) or marks[i]:
            out.append(f"{BADGE}{ord(ch):04X}⟧")
            found = True
        else:
            out.append(ch)
    return "".join(out), found
