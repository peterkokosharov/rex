# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Secret folders and secret files (security steps 7a, 7k): the lists, the name check and the folding, in one place.

Secret FOLDERS (``SECRET_DIRS``: ``.ssh``, the Claude folder, ``.aws``, ``.gnupg``, ``.kube``, ``.docker``,
``.password-store``) and secret FILES (``SECRET_FILES``: ``.env``, keys, tokens, credentials; ``*.pub`` and
``.env.example`` are not secrets). Names are folded first (NFKC, no zero-width characters, Cyrillic / Greek look-alikes
mapped to Latin, case, ``\\`` -> ``/``, no trailing dots or spaces, no NTFS ``:stream`` suffix), so ``.ENV``,
``.env::$DATA``, a Cyrillic ``.env`` and a full-width-dot ``.env`` are all ``.env``.

* Normal mode: a fileops read / grep / write or an edit of an explicit secret file ASKS (``actions.py``); the allow buffer
  never holds a secret path (``buffer_target`` is None); ``a`` writes the exact rule. ``list`` / ``glob`` show names only.
* Skip mode (``--dangerously-skip-permissions``): a tool call or a bash command that names a secret folder or file is
  denied, unless a user allow rule names that file. Best effort: a name built at run time (a variable, split quotes) is
  not seen; the opaque-command refusal and the Docker guard are the other layers.
* ``prune_walk`` keeps ``grep`` over a folder away from secret files (both modes) and secret folders (skip mode).
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from fnmatch import fnmatchcase
from typing import Any

SECRET_DIRS = (".ssh", ".claude", ".aws", ".gnupg", ".kube", ".docker", ".password-store")
SECRET_NAMES = SECRET_DIRS  # the name this tuple had before 7k
# Matched against the folded file name, or ``folder/name`` for the entries with a slash.
SECRET_FILES = (".env*", "#.env#", ".#.env*", "*.env", "*.env.*", ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".pgpass",
                ".my.cnf", ".htpasswd", "credentials", "credentials.json", "*.pem", "*.key", "*.p12", "*.pfx",
                "*.jks", "*.keystore", "*.kdbx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "secrets.yaml", "secrets.yml",
                "*.keychain", "*.keychain-db", "terraform.tfvars", "*.tfstate", ".git/config", ".kube/config",
                ".docker/config.json")
NOT_SECRET = ("*.pub", ".env.example", ".env.sample", ".env.template")
# Cyrillic a e o p c y x i j s and Greek o r a (the look-alikes of Latin letters) -> Latin
_LOOKALIKE = str.maketrans("\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u03bf\u03c1\u03b1", "aeopcyxijsopa")
_NAMES = "|".join(re.escape(n) for n in SECRET_DIRS)
_WORD = re.compile(rf"(?:^|[\s/\\\"'=:~(<>;|&`{{,])(?P<n>{_NAMES})(?=$|[\s/\\\"';|&)<>`}},:*?])")
_SPLIT = re.compile(r"[\s\"'`;|&<>(){},=]+")
_PATH_KEYS = ("path", "root", "src", "source", "dest", "destination", "from", "to", "target", "file", "cwd")
_TEXT_KEYS = ("pattern", "include")  # a folder name in a grep pattern counts; a file name does not (a pattern is not a path)
_NAMES_ONLY = ("list", "glob")
_SCAN_CHARS = 20_000  # a command over 16 KB is "too complex" and asks (denied under skip) anyway: never scan megabytes
_PRINTS = re.compile(r"\s*(?:echo|printf)\s[^<>|&;`$()\n]*", re.I)  # a plain echo reads no file: its words are text
MESSAGE = ("Permission denied (secret folder or file: .ssh, .aws, .gnupg, .env, keys and similar are refused while "
           "permissions are skipped; best effort. Run without --dangerously-skip-permissions to be asked, or allow "
           "one file with a rule such as fileops(read:config/app.pem) in permissions.allow)")


def fold(text: Any) -> str:
    """NFKC, no format characters (zero-width), look-alikes mapped to Latin, case-folded."""
    plain = "".join(c for c in unicodedata.normalize("NFKC", str(text)) if unicodedata.category(c) != "Cf")
    return plain.casefold().translate(_LOOKALIKE)


def _parts(path: str) -> list[str]:
    """The components of a folded path: no ``:stream`` suffix (a drive ``c:`` stays), no trailing dots or spaces."""
    out = []
    for raw in fold(path).replace("\\", "/").split("/"):
        part = raw if re.fullmatch(r"[a-z]:", raw) else raw.partition(":")[0]
        part = part.rstrip(". ")
        if part:
            out.append(part)
    return out


_BACKUP = re.compile(r"(?:~|\.(?:bak|orig|old|save|swp|swo))+$")  # an editor / backup copy of a secret: ``.env~``


def _key(parts: list[str]) -> str:
    if not parts or any(fnmatchcase(parts[-1], p) for p in NOT_SECRET):
        return ""
    pair = "/".join(parts[-2:])
    return next((p if "/" in p else parts[-1] for p in SECRET_FILES if fnmatchcase(pair if "/" in p else parts[-1], p)), "")


def secret_file(path: str) -> str:
    """The key (the name, or ``folder/name``) of the secret-file entry that ``path`` is, else ``""``."""
    parts = _parts(path)
    plain = _BACKUP.sub("", parts[-1]) if parts else ""
    return _key(parts) or (_key([*parts[:-1], plain]) if plain and plain != parts[-1] else "")


def glob_secret(arg: str, posix: bool = True) -> bool:
    """A glob (``* ? [``) in ``arg`` that could match a secret name: ``.e*``, ``.[e]nv``, ``.en?``, ``.*``, ``.gi?/config``,
    ``id_r?a``. On POSIX a leading ``*`` / ``?`` never matches a dotfile; a pattern of wildcards only is not suspect."""
    if not re.search(r"[*?\[]", arg):
        return False
    segs = [x for x in posixpath.normpath(fold(arg).replace("\\", "/")).split("/") if x]
    cands = [(seg, e) for seg in segs[-1:] for e in SECRET_FILES if "/" not in e]
    cands += [(seg, e.replace("*", "")) for seg in segs[-1:] for e in SECRET_FILES if "/" not in e and "*" in e]
    cands += [("/".join(segs[-2:]), e) for e in SECRET_FILES if "/" in e] + [(seg, d) for seg in segs for d in SECRET_DIRS]
    return any(re.search(r"[^*?\[\]!^/-]", pat) and fnmatchcase(entry, pat) and not (posix and entry[0] == "." and pat[0] in "*?")
               for pat, entry in cands)


def _dirs(text: str) -> list[str]:
    return [m.group("n") for m in _WORD.finditer(fold(text))]


def names_in(text: Any, files: bool = True) -> list[str]:
    """The secret folder names (and, with ``files``, secret-file keys) that free text (a command line or a path) names."""
    text = str(text)[:_SCAN_CHARS]
    found = _dirs(text)
    if files:
        found += [key for tok in set(_SPLIT.split(text)) if tok and (key := secret_file(tok))]
    return found


def names_secret(text: Any) -> bool:
    """True when ``text`` (a command line or a path) names a secret folder or file."""
    return bool(names_in(text))


def secret_names(tool: str, args: dict[str, Any]) -> list[str]:
    """What a tool call names that is secret (folder names, file keys). ``list`` / ``glob`` show names only: for them
    only folders count."""
    if tool == "bash":
        command = str(args.get("command", ""))
        return names_in(command, files=not _PRINTS.fullmatch(command))
    if tool not in ("fileops", "edit"):
        return []
    files = str(args.get("operation") or args.get("op") or "read") not in _NAMES_ONLY
    found: list[str] = []
    for key in _PATH_KEYS:
        found += names_in(args[key], files) if args.get(key) else []
    for key in _TEXT_KEYS:
        found += _dirs(str(args[key])) if args.get(key) else []
    return found


def touches_secret(tool: str, args: dict[str, Any]) -> bool:
    """A bash command, a fileops or an edit call that names a secret folder or file."""
    return bool(secret_names(tool, args))


def rule_names(rule: str | None, names: list[str]) -> bool:
    """Does an allow rule (``fileops(read:config/app.pem)``) name every secret in ``names``? A rule with a wildcard in
    place of the name (``fileops(read:*)``) does not."""
    text = fold(rule or "").replace("\\", "/")
    return bool(names) and all(n in text for n in names)


def _secret_path(text: Any) -> bool:
    return any(part in SECRET_DIRS for part in _parts(str(text)))


def hide(result: Any) -> Any:
    """A fileops list / glob / grep result without paths inside a secret folder (other results pass unchanged)."""
    if isinstance(result, dict):
        return {k: hide(v) if k in ("files", "matches") else v for k, v in result.items()}
    if isinstance(result, list):
        return [x for x in result if not _secret_path(x.get("path", "") if isinstance(x, dict) else x)]
    return result


def prune_walk(walk: Any, folders: bool = True) -> Any:
    """An ``os.walk`` style iterator that skips secret files and, with ``folders``, never descends into a secret
    folder (edits ``dirnames`` in place). Files are skipped in every mode; folders only while permissions are skipped."""
    for dirpath, dirnames, fnames in walk:
        if folders:
            dirnames[:] = [d for d in dirnames if fold(d) not in SECRET_DIRS]
        yield dirpath, dirnames, [f for f in fnames if not secret_file(f)]
