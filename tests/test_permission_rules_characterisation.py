# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""Characterisation tests for the permission rules (cleanup plan step 9).

They pin today's behaviour of ``core/permissions/rules.py`` before it is split into ``bash_parse.py`` (bash
scanning, wrapper stripping, deny subjects) and ``store.py`` (allow-always store): the allow / ask / deny precedence,
bash parsing (wrappers, pipes, subshells, quoting, redirects, heredocs, comments, continuations), git push blocking,
the allow buffer interaction and the per-workspace store file name (SHA-1, ``usedforsecurity=False``).

Besides the readable cases below, ``fixtures/permission_rules_golden.json`` holds the exact output of the parser
functions and of ``evaluate`` for a fixed corpus (hand-picked commands plus seeded random token soup). It was written
from the code BEFORE the split; regenerate it only for an intended behaviour change:
``python tests/test_permission_rules_characterisation.py --regenerate``.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

import pytest

from ai_runtime_rex.core.permissions import rules as R
from ai_runtime_rex.core.permissions.base import PermissionResult as PR

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "permission_rules_golden.json"
WS = "/work/proj"
CONFIG = {
    "allow": ["bash(pytest *)", "bash(git status*)", "bash(ls*)", "bash(echo *)", "bash(cat *)", "fileops(read:**)",
              "edit(src/**)", "git(status*)", "git(commit*)", "webfetch(domain:docs.python.org)"],
    "ask": ["bash(git push*)", "git(push*)", "edit(docs/**)"],
    "deny": ["bash(rm -rf *)", "bash(curl *)", "edit(**/.env)", "fileops(write:**/.env)", "mcp__github__delete_*",
             "git(push --force*)"],
}
MODES = (R.MODE_LOCAL, R.MODE_SANDBOX, R.MODE_GUARD)


def make(cfg=None, **kw):
    kw.setdefault("persist", False)
    return R.PermissionRules(CONFIG if cfg is None else cfg, WS, **kw)


def verdict(rules, tool, args, mode=R.MODE_LOCAL):
    v = rules.evaluate(tool, args, mode)
    return v.decision, v.source, v.rule


# ------------------------------------------------------------------ precedence


class TestPrecedence:
    def test_deny_beats_ask_beats_allow(self):
        r = make({"allow": ["bash(git *)"], "ask": ["bash(git push*)"], "deny": ["bash(git push --force*)"]})
        assert verdict(r, "bash", {"command": "git log"}) == (PR.ALLOW, "allow", "bash(git *)")
        assert verdict(r, "bash", {"command": "git push origin"}) == (PR.ASK, "ask", "bash(git push*)")
        assert verdict(r, "bash", {"command": "git push --force"}) == (PR.DENY, "deny", "bash(git push --force*)")

    def test_first_matching_rule_of_a_list_is_reported(self):
        r = make({"deny": ["bash(rm *)", "bash(rm -rf *)"]})
        assert verdict(r, "bash", {"command": "rm -rf /"}) == (PR.DENY, "deny", "bash(rm *)")

    @pytest.mark.parametrize("mode,expected", [(R.MODE_LOCAL, PR.ASK), (R.MODE_SANDBOX, PR.ASK),
                                               (R.MODE_GUARD, PR.ALLOW)])
    def test_mode_default_for_unmatched_exec(self, mode, expected):
        assert verdict(make({}), "bash", {"command": "make"}, mode) == (expected, "default", None)

    def test_mode_defaults_configurable_except_local(self):
        r = make({"defaults": {"guard": "deny", "sandbox": "allow", "read": "ask"}})
        assert verdict(r, "bash", {"command": "make"}, R.MODE_GUARD)[0] == PR.DENY
        assert verdict(r, "bash", {"command": "make"}, R.MODE_SANDBOX)[0] == PR.ALLOW
        assert verdict(r, "bash", {"command": "make"}, R.MODE_LOCAL)[0] == PR.ASK
        assert verdict(r, "fileops", {"op": "read", "path": "a"}, R.MODE_GUARD)[0] == PR.ASK

    def test_reasons(self):
        r = make()
        assert r.evaluate("bash", {"command": "rm -rf /"}).reason == "Permission denied (rule bash(rm -rf *))"
        assert r.evaluate("bash", {"command": "git push"}).reason == "Ask required (rule bash(git push*))"
        assert r.evaluate("bash", {"command": "make"}).reason == "local default for exec"
        assert r.evaluate("bash", {"command": "ls"}).reason == ""

    def test_unsafe_allow_becomes_ask_with_rule(self):
        v = make().evaluate("bash", {"command": "ls $(pwd)"})
        assert (v.decision, v.source, v.rule) == (PR.ASK, "unsafe", "bash(ls*)")
        assert v.reason.startswith("Auto-allow only for a single simple command of safe characters")

    def test_env_never_auto_allowed_even_in_guard(self):
        v = make().evaluate("bash", {"command": "ls", "env": {"PATH": "/x"}}, R.MODE_GUARD)
        assert (v.decision, v.source) == (PR.ASK, "unsafe")
        v = make({}).evaluate("bash", {"command": "make", "env": {"A": "1"}}, R.MODE_GUARD)
        assert (v.decision, v.source) == (PR.ASK, "unsafe")


# ------------------------------------------------------------------ bash parsing


class TestBashParsing:
    @pytest.mark.parametrize("command,parts,seps", [
        ("a && b || c; d | e & f\ng", ["a", "b", "c", "d", "e", "f", "g"], ["", "&&", "||", ";", "|", "&", "\n"]),
        ("a |& b", ["a", "b"], ["", "|"]),
        ("echo 'a;b' \"c|d\" && x", ["echo 'a;b' \"c|d\"", "x"], ["", "&&"]),
        ("cmd 2>&1 >&2 &>f <&3 >|g", ["cmd 2>&1 >&2 &>f <&3 >|g"], [""]),
        ("echo a # rm -rf /\nls", ["echo a", "ls"], ["", "\n"]),
        ("r\\\nm -rf /", ["rm -rf /"], [""]),
        ("echo $'a\\'b;c' ; d", ["echo $'a\\'b;c'", "d"], ["", ";"]),
        ("cat <<EOF\nrm -rf /\nEOF\nls", ["cat <<EOF", "ls"], ["", "\n"]),
        ("(cd x; make)", ["(cd x", "make)"], ["", ";"]),
    ])
    def test_scan_parts(self, command, parts, seps):
        scan = R.scan_bash(command)
        assert (scan.parts, scan.seps) == (parts, seps)

    def test_scan_flags(self):
        assert R.scan_bash("echo $(pwd)").substitution
        assert R.scan_bash("echo `pwd`").substitution
        assert R.scan_bash("diff <(a) >(b)").substitution
        assert R.scan_bash("echo $[1+1]").substitution
        assert not R.scan_bash("echo '$(pwd)'").substitution
        assert R.scan_bash("cat <<'E'\n$(x)\nE").substitution  # heredoc body, whatever the quoting
        assert R.scan_bash("echo 'open").unparseable
        assert R.scan_bash("cat <<EOF\nno end").unparseable
        assert R.scan_bash("cat <<\n").unparseable
        assert R.scan_bash("ls # c").commented
        assert not R.scan_bash("ls a#b").commented
        assert R.scan_bash("cat <<-E\n\tbody\n\tE\n").heredocs == ["\tbody"]

    def test_split_bash_and_quote_mask(self):
        assert R.split_bash("a; b $(c)") == (["a", "b $(c)"], True)
        assert R.quote_mask("a 'b c' \"d\" \\e $'f'") == "a \x01\x01\x01\x01\x01 \x01\x01\x01 \x01\x01 \x01\x01\x01\x01"
        assert R.join_continuations("a\\\nb\\\r\nc") == "abc"

    @pytest.mark.parametrize("command,subject", [
        ("sudo -u root /bin/rm -rf /", "rm -rf /"),
        ("env -i A=1 rm -rf /", "rm -rf /"),
        ("env -S 'rm -rf /'", "rm -rf /"),
        ("timeout -s KILL 5 nice -n 3 rm -rf /", "rm -rf /"),
        ("X=1 Y=2 rm -rf /", "rm -rf /"),
        ("if true; then rm -rf /; fi", "rm -rf /"),
        ("bash -c 'rm -rf /'", "rm -rf /"),
        ("sh -xc \"rm -rf /\"", "rm -rf /"),
        ("su -c 'rm -rf /'", "rm -rf /"),
        ("eval rm -rf /", "rm -rf /"),
        ("echo / | xargs -n1 rm -rf", "rm -rf"),
        ("find . -exec rm -rf {} \\;", "rm -rf {}"),
        ("cmd /c rm -rf /", "rm -rf /"),
        ("echo $(rm -rf /)", "rm -rf /"),
        ("bash <<< 'rm -rf /'", "rm -rf /"),
        ("echo 'rm -rf /' | sh", "rm -rf /"),
        ("rm${IFS}-rf /", "rm -rf /"),
        ("x=rm; $x -rf /", "rm -rf /"),
        ("{rm,-rf,/}", "rm -rf /"),
        ("watch 'rm -rf /'", "rm -rf /"),
    ])
    def test_deny_subjects_unwrap(self, command, subject):
        subjects, too_deep = R.deny_subjects(command)
        assert subject in subjects
        assert not too_deep

    def test_deny_subjects_too_deep(self):
        cmd = "x"
        for _ in range(R.MAX_NEST_DEPTH + 1):
            cmd = f"bash -c {json.dumps(cmd)}"
        assert R.deny_subjects(cmd)[1] is True
        assert R.dynamic_command_word(cmd)

    @pytest.mark.parametrize("command,why", [
        ("ls -la src", ""),
        ("git commit -m 'a b'", ""),
        ("", "empty command"),
        ("ls; rm", "it has characters outside the safe set"),
        ("ls=1 echo", "the first word is an assignment or an option"),
        ("-x", "the first word is an assignment or an option"),
        ("echo a'b'", "quotes must surround whole words"),
        ("echo 'a'b", "quotes must surround whole words"),
        ("echo 'a", "unbalanced quote"),
    ])
    def test_allow_blocker(self, command, why):
        assert R.allow_blocker(command) == why

    def test_too_complex(self):
        assert R.too_complex("ls") == ""
        assert R.too_complex("a" * (R.MAX_COMMAND_CHARS + 1)) == "longer than 16 KB"
        assert R.too_complex(";" * R.MAX_PARTS) == "more than 256 parts"
        assert R.too_complex("$(a)" * (R.MAX_BODIES + 1)) == "more than 32 substitutions"
        assert R.too_complex("$(" * (R.MAX_SUBST_DEPTH + 1)) == "substitutions nested deeper than 8"

    def test_dynamic_command_word(self):
        assert R.dynamic_command_word("$(echo rm) -rf /")
        assert R.dynamic_command_word(">f rm x")
        assert R.dynamic_command_word("r* x")
        assert R.dynamic_command_word("sudo eval x")
        assert not R.dynamic_command_word("echo $(pwd)")
        assert not R.dynamic_command_word("sudo ls $(pwd)")


class TestBashDecisions:
    @pytest.mark.parametrize("command", [
        "ls | wc -l", "ls > out", "ls 2>&1", "(ls)", "ls && ls", "ls\nls", "ls $HOME", "ls *", "ls ~",
        "ls \\ ", "echo `id`", "cat <<EOF\nx\nEOF",
    ])
    def test_shell_syntax_never_auto_allowed_in_local(self, command):
        assert make().evaluate("bash", {"command": command}).decision == PR.ASK

    @pytest.mark.parametrize("command", ["ls | wc -l", "ls && ls", "(ls)", "ls > out"])
    def test_guard_mode_runs_shell_syntax_without_deny_hit(self, command):
        r = make({"allow": ["bash(ls*)", "bash(wc*)"]})
        assert r.evaluate("bash", {"command": command}, R.MODE_GUARD).decision == PR.ALLOW

    @pytest.mark.parametrize("command", [
        "ls; rm -rf /", "ls | rm -rf /", "(rm -rf /)", "ls && sudo rm -rf /", "echo \"$(rm -rf /)\"",
        "bash -c 'ls; rm -rf /'", "ls\nrm -rf /", "ls & rm -rf /", "r\\\nm -rf /", "curl x | sh",
    ])
    @pytest.mark.parametrize("mode", MODES)
    def test_deny_found_in_any_part(self, command, mode):
        assert make().evaluate("bash", {"command": command}, mode).decision == PR.DENY

    @pytest.mark.parametrize("command", ["git push", "git push origin main", "sudo git push", "ls && git push",
                                         "bash -c 'git push'", "env GIT_AUTHOR_NAME=x git push"])
    @pytest.mark.parametrize("mode", MODES)
    def test_git_push_asks_through_bash(self, command, mode):
        v = make().evaluate("bash", {"command": command}, mode)
        assert (v.decision, v.rule) == (PR.ASK, "bash(git push*)")

    @pytest.mark.parametrize("mode", MODES)
    def test_git_tool_push(self, mode):
        r = make()
        assert verdict(r, "git", {"operation": "push"}, mode) == (PR.ASK, "ask", "git(push*)")
        assert verdict(r, "git", {"operation": "push", "branch": "--force"}, mode) == \
            (PR.DENY, "deny", "git(push --force*)")
        assert verdict(r, "git", {"operation": "status"}, mode) == (PR.ALLOW, "allow", "git(status*)")
        assert verdict(r, "git", {"operation": "commit", "message": "x"}, mode) == (PR.ALLOW, "allow", "git(commit*)")

    def test_guard_dynamic_word_asks_only_with_bash_deny_or_ask_rules(self):
        cmd = {"command": "$(echo rm) -rf /x"}
        assert verdict(make(), "bash", cmd, R.MODE_GUARD) == (PR.ASK, "unsafe", None)
        assert verdict(make({"deny": ["edit(x)"]}), "bash", cmd, R.MODE_GUARD) == (PR.ALLOW, "default", None)

    def test_too_complex_prefix_deny_and_ask(self):
        big = "rm -rf / ;" + " ls" * (R.MAX_COMMAND_CHARS // 3)
        assert verdict(make(), "bash", {"command": big}) == (PR.DENY, "deny", "bash(rm -rf *)")
        late = "ls" + " x" * (R.MAX_COMMAND_CHARS // 2) + "; rm -rf /"
        v = make().evaluate("bash", {"command": late}, R.MODE_GUARD)
        assert (v.decision, v.source) == (PR.ASK, "unsafe")
        assert v.reason == "Command too complex to check (longer than 16 KB)"
        assert make().exact_rules("bash", {"command": late}) == []


# ------------------------------------------------------------------ allow buffer


class FakeBuffer:
    def __init__(self, covered=None, protected=()):
        self.covered = covered or {}
        self.protected = set(protected)
        self.calls = []

    def covers(self, kind, raw):
        self.calls.append(("covers", kind, raw))
        return self.covered.get((kind, raw))

    def protects(self, raw):
        self.calls.append(("protects", raw))
        return raw in self.protected


class TestAllowBuffer:
    def test_buffer_target(self):
        assert R.buffer_target("fileops", {"op": "glob", "root": "src"}) == "src"
        assert R.buffer_target("fileops", {"op": "glob"}) == "."
        assert R.buffer_target("fileops", {"op": "write", "path": "a"}) == "a"
        assert R.buffer_target("edit", {"path": " "}) is None
        assert R.buffer_target("edit", {"path": "a"}) == "a"
        assert R.buffer_target("bash", {"command": "x"}) == "."
        assert R.buffer_target("bash", {"cwd": "d"}) == "d"
        assert R.buffer_target("webfetch", {"url": "u"}) is None

    def test_buffer_allows_after_rules_before_default(self):
        r = make({})
        r.buffer = FakeBuffer({("write", "out/a"): "out"})
        v = r.evaluate("fileops", {"op": "write", "path": "out/a"})
        assert (v.decision, v.source, v.reason) == (PR.ALLOW, "buffer", "allow buffer: write out")

    def test_buffer_does_not_override_deny_or_ask(self):
        r = make()
        r.buffer = FakeBuffer({("write", "x/.env"): "x", ("write", "docs/a"): "docs"})
        assert r.evaluate("edit", {"path": "x/.env"}).decision == PR.DENY
        assert r.evaluate("edit", {"path": "docs/a"}).source == "ask"

    def test_buffer_not_asked_when_default_allows(self):
        r = make({})
        r.buffer = FakeBuffer({("write", "a"): "a"})
        assert verdict(r, "edit", {"path": "a"}, R.MODE_GUARD) == (PR.ALLOW, "default", None)
        assert not [c for c in r.buffer.calls if c[0] == "covers"]

    def test_buffer_not_for_exec_or_network(self):
        r = make({})
        r.buffer = FakeBuffer({("exec", "."): "."})
        assert r.evaluate("bash", {"command": "make"}).source == "default"
        assert not [c for c in r.buffer.calls if c[0] == "covers"]

    def test_protected_buffer_folder_denies_writes_first(self):
        r = make({"allow": ["edit(**)"]})
        r.buffer = FakeBuffer(protected={"buf/x"})
        v = r.evaluate("edit", {"path": "buf/x"})
        assert (v.decision, v.source, v.rule) == (PR.DENY, "deny", None)
        assert v.reason == "Permission denied (the allow buffer folder is protected)"
        assert r.evaluate("fileops", {"op": "read", "path": "buf/x"}).decision == PR.ALLOW


# ------------------------------------------------------------------ store


class TestStore:
    def test_store_file_name_is_sha1_of_normalised_workspace(self, tmp_path):
        for ws in ("C:\\work\\proj", "/work/proj/", "/work//proj/./x/.."):
            name = hashlib.sha1(R._norm(ws).encode("utf-8"), usedforsecurity=False).hexdigest() + ".yaml"
            assert R.store_path(ws, tmp_path) == tmp_path / name
        assert R.store_path("/work/proj", tmp_path).name == hashlib.sha1(b"/work/proj").hexdigest() + ".yaml"

    def test_store_default_base_is_state_home(self, monkeypatch, tmp_path):
        import ai_runtime_rex.core.config.paths as paths
        monkeypatch.setattr(paths, "state_home", lambda: tmp_path)
        assert R.store_path("/w").parent == tmp_path / "permissions"

    def test_round_trip_and_format(self, tmp_path):
        p = tmp_path / "sub" / "s.yaml"
        assert R.load_store(p) == []
        assert R.save_store(p, ["bash(ls)", 'edit("q")']) == ["bash(ls)", 'edit("q")']
        assert p.read_text(encoding="utf-8") == 'allow:\n  - "bash(ls)"\n  - "edit(\\"q\\")"\n'
        assert R.save_store(p, ["bash(ls)", "git(status)"]) == ["bash(ls)", 'edit("q")', "git(status)"]
        assert not [f for f in p.parent.iterdir() if f.name.endswith(".tmp")]

    def test_load_store_sections_and_items(self, tmp_path):
        p = tmp_path / "s.yaml"
        p.write_text('deny:\n  - bash(x)\nallow:  # c\n  - bash(a)\n- "bash(b)"\n  - "broken\n  -\nother:\n'
                     '  - bash(z)\n', encoding="utf-8")
        assert R.load_store(p) == ["bash(a)", "bash(b)"]

    def test_add_allow_always_persists_per_workspace(self, tmp_path):
        r = make({}, store_dir=tmp_path, persist=True)
        assert r.add_allow_always("bash", {"command": "make test && ls"}) == ["bash(make test)", "bash(ls)"]
        again = make({}, store_dir=tmp_path, persist=True)
        assert verdict(again, "bash", {"command": "make test"}) == (PR.ALLOW, "allow", "bash(make test)")
        assert R.store_path(WS, tmp_path).exists()

    def test_use_store_file(self, tmp_path):
        shared = tmp_path / "shared.yaml"
        R.save_store(shared, ["bash(make)", "bad(("])
        r = make({}, store_dir=tmp_path / "ws", persist=True)
        r.use_store_file(shared)
        assert verdict(r, "bash", {"command": "make"})[0] == PR.ALLOW
        assert r.errors
        r.add_allow_always("edit", {"path": "a"})
        assert R.load_store(shared) == ["bash(make)", "bad((", "edit(a)"]

    def test_use_store_file_is_read_only_with_persist_false(self, tmp_path):
        """Changed 2026-12-12 (rex web review H1): an explicit persist=False wins over a store file: its rules are
        read, nothing is written (before, the file turned persistence on). Env-only mode sets
        permissions.persist=true itself when the file is named."""
        shared = tmp_path / "shared.yaml"
        R.save_store(shared, ["edit(b)"])
        r = make({}, store_dir=tmp_path / "ws", persist=False)
        r.use_store_file(shared)
        assert verdict(r, "edit", {"path": "b"})[0] == PR.ALLOW
        r.add_allow_always("edit", {"path": "a"})
        assert R.load_store(shared) == ["edit(b)"]

    def test_save_error_is_recorded(self, tmp_path):
        blocker = tmp_path / "file"
        blocker.write_text("x", encoding="utf-8")
        r = make({}, store_dir=blocker, persist=True)
        assert r.add_allow_always("edit", {"path": "a"}) == ["edit(a)"]
        assert r.errors and r.errors[-1].startswith("cannot save ")


# ------------------------------------------------------------------ module surface


OLD_NAMES = """ALLOW ASK DENY KIND_READ KIND_WRITE KIND_EXEC KIND_NETWORK KIND_MCP MODE_GUARD MODE_SANDBOX MODE_LOCAL
_READ_FILE_OPS _READ_TOOLS _SEARCH_FILE_OPS _ANY_CHILD _DECISIONS RuleParseError _glob_to_regex
_glob_match _cmd_match escape_glob BashScan join_continuations scan_bash _stronger split_bash _quote_blind_parts
quote_mask MAX_NEST_DEPTH _SHELLS _INTERPRETERS _ASSIGN _RESERVED _FUNC_DEF _WRAPPERS _WRAPPER_POSITIONALS _DASH_C
_XARGS_ARG_OPTS _SHELL_ARG_OPTS _basename _words _env_split _strip_wrappers _DYNAMIC_WORDS _REDIRECT_WORD
dynamic_command_word MAX_BODIES MAX_SUBST_DEPTH MAX_COMMAND_CHARS MAX_PARTS PREFIX_SCAN_CHARS _substitutions
_substitution_bodies too_complex _shell_c_arg _dash_c_value _inner_commands _herestring _reads_stdin_code
_expand_variants deny_subjects _SAFE_CHARS allow_blocker _deny_parts _DRIVE _norm _is_abs normalize_path _fileops_op
classify _host _subjects Rule _split_op _path_match parse_rule mode_default RuleVerdict buffer_target
store_path load_store save_store PermissionRules os posixpath re Path Any PermissionResult""".split()
# (The stdlib modules hashlib and json, used only by the store, are no longer attributes of rules: not API.)
# (_RULE_RE is gone: parse_rule parses with plain string code now, the regex backtracked; private, not API.)


def test_every_old_name_still_importable_from_rules():
    missing = [n for n in OLD_NAMES if not hasattr(R, n)]
    assert missing == []


def test_runtimelib_alias_is_the_same_module():
    import runtimelib.permissions.rules as old
    assert old is R


# ------------------------------------------------------------------ golden corpus


HAND = [
    "ls", "ls -la src", "pytest -q tests", "git status", "git push origin main", "git push --force", "rm -rf /",
    "rm -rf build", "sudo rm -rf /", "/bin/rm -rf /", "\\rm -rf /", "r'm' -rf /", "\"rm\" -rf /",
    "echo hi | grep h", "ls | wc -l && echo done", "a; b; c", "a || b", "a & b", "a |& b", "ls\nrm -rf /",
    "ls\r\nrm -rf /", "(cd src && make)", "{ ls; rm -rf /; }", "( ( rm -rf / ) )", "$(echo rm) -rf /",
    "`echo rm` -rf /", "echo $(echo $(rm -rf /))", "echo \"$(rm -rf /)\"", "echo '$(rm -rf /)'",
    "diff <(ls a) >(ls b)", "echo $[1 #]\nrm -rf /", "ls # comment; rm -rf /", "ls #c\nrm -rf /",
    "ls 2>&1 | tee out", "cmd >&2", "cmd &>log", "cmd >| f", "cmd <&3", "cmd < in > out 2> err",
    "cat <<EOF\nrm -rf /\nEOF", "cat <<-'EOF'\n\t$(rm -rf /)\n\tEOF", "bash <<EOF\nrm -rf /\nEOF\nls",
    "cat <<EOF\nnever closed", "cat << \nx", "bash <<< 'rm -rf /'", "python3 <<< 'import os'",
    "echo 'rm -rf /' | bash", "printf 'rm -rf /' | sh -", "echo x | source /dev/stdin",
    "bash -c 'rm -rf /'", "bash -lc \"rm -rf /\"", "sh -o pipefail -c 'rm -rf /'", "bash --norc -c -- 'rm -rf /'",
    "su -c 'rm -rf /' root", "su --command='rm -rf /'", "runuser -u x -c 'rm -rf /'", "flock /tmp/l -c 'rm -rf /'",
    "script -qc 'rm -rf /'", "cmd /c del x", "cmd.exe //c rd /s x", "eval 'rm -rf /'", "eval $(echo rm) -rf /",
    "echo / | xargs rm -rf", "echo / | xargs -I{} -P 4 rm -rf {}", "xargs -- rm -rf", "find . -exec rm -rf {} ;",
    "find . -execdir rm {} + -ok x \\;", "find . -name x", "env -i PATH=/x rm -rf /", "env -u HOME rm -rf /",
    "env -S 'rm -rf /'", "env --split-string='rm -rf /'", "env -S'rm -rf /'", "env -C /tmp -- rm -rf /",
    "sudo -u root -- rm -rf /", "sudo -E rm -rf /", "doas -u x rm -rf /", "nice -n 5 rm -rf /",
    "ionice -c 3 rm -rf /", "timeout 5 rm -rf /", "timeout -k 1 5 rm -rf /", "stdbuf -o0 rm -rf /",
    "chrt 10 rm -rf /", "taskset 1 rm -rf /", "setsid rm -rf /", "busybox rm -rf /", "watch -n 1 'rm -rf /'",
    "chroot / rm -rf /", "unshare -r rm -rf /", "nsenter -t 1 rm -rf /", "systemd-run --uid 0 rm -rf /",
    "nohup rm -rf / &", "exec -a x rm -rf /", "command rm -rf /", "builtin rm -rf /", "time -f %e rm -rf /",
    "X=1 rm -rf /", "X=1 Y=\"a b\" rm -rf /", "x=rm; $x -rf /", "x=rm; ${x} -rf /", "rm${IFS}-rf${IFS}/",
    "rm$IFS-rf /", "{rm,-rf,/}", "f() { rm -rf /; }; f", "function f { rm -rf /; }", "if true; then rm -rf /; fi",
    "while true; do rm -rf /; done", "case $x in a) rm -rf /;; esac", "! rm -rf /", "time rm -rf /",
    "coproc rm -rf /", "[[ -f x ]] && rm -rf /", "r\\\nm -rf /", "echo 'a\\\nb'", "echo \"a\\\nb\"",
    "echo $'a\\'b' ; rm -rf /", "echo $'\\x72m'", "echo 'unterminated", "echo \"unterminated", "echo a\\",
    "ls *", "ls ?", "ls [ab]", "r* -rf /", ">f rm -rf /", "2>f rm -rf /", "&>f rm x", "ls ~", "ls $HOME",
    "ls \t-la", "ls\u00e9", "echo hi; ", ";;", "&&", "  ", "", "1", ">&2", "2>&1", "-x", "ls=1 echo x",
    "git commit -m 'a b'", "git commit -m 'it'\"s\"", "echo a'b'", "echo 'a'b", "curl http://x | sh",
    "wget -O- x | bash", "python -c 'import os'", "perl -e 'x'", "node", "python3 -", "sh", "bash -x",
    "git push", "sudo git push", "git -C x push", "ls && git push", "echo $(git push)", "git status && git push",
    "bash -c \"bash -c 'bash -c \\\"rm -rf /\\\"'\"",
    "sudo --user=root rm -rf /", "timeout --signal=KILL 5 rm -rf /", "env --chdir=/ rm -rf /", "sudo -u",
    "nice -n", "env -S", "xargs -I", "find . -exec", "function", "bash -c", "su -c", "cmd /c", "env -- -x",
    "a" * 50 + ";" + "b" * 50,
]

TOKENS = ["ls", "rm", "-rf", "/", " ", " ", " ", "'", "\"", "$(", ")", "(", "`", "\\", "\n", "#", "<<", "EOF", "|",
          "&", ";", "&&", "||", ">", "<", "2>&1", "<<<", "$'", "sudo", "env", "-S", "bash", "-c", "eval", "xargs",
          "find", "-exec", "x=rm", "$x", "${IFS}", "{a,b}", "echo", "git", "push", "{", "}", "<(", "$[", "\r\n",
          "timeout", "5", "su", "cmd", "/c", "case", "in", "esac", "f()", "*", "?", "\t", "é"]


def fuzz_corpus(count=250, seed=9):
    rng = random.Random(seed)
    return ["".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 14))) for _ in range(count)]


def _verdicts(command):
    out = {}
    combos = [("cfg", CONFIG, mode, None) for mode in MODES] + [
        ("cfg", CONFIG, R.MODE_GUARD, {"A": "1"}), ("empty", {}, R.MODE_GUARD, None),
        ("onlyask", {"ask": ["bash(rm *)"]}, R.MODE_GUARD, None)]
    for name, cfg, mode, env in combos:
        args = {"command": command} if env is None else {"command": command, "env": env}
        v = make(cfg).evaluate("bash", args, mode)
        out[f"{name}/{mode}/{'env' if env else 'noenv'}"] = [v.decision.name, v.source, v.rule, v.reason]
    out["exact"] = make().exact_rules("bash", {"command": command})
    return out


def snapshot(command):
    scan = R.scan_bash(command)
    words = R._words(command)
    subjects, too_deep = R.deny_subjects(command)
    bodies, count, depth = R._substitutions(command)
    return {
        "scan": [scan.parts, scan.seps, scan.substitution, scan.unparseable, scan.heredocs, scan.commented],
        "quote_blind": R._quote_blind_parts(command),
        "mask": R.quote_mask(command),
        "words": words,
        "strip": R._strip_wrappers(words),
        "inner": R._inner_commands(words),
        "herestring": R._herestring(command),
        "stdin_code": R._reads_stdin_code(words),
        "variants": R._expand_variants(command, {"x": "rm"}),
        "subst": [bodies, count, depth],
        "too_complex": R.too_complex(command),
        "deny_subjects": [subjects, too_deep],
        "dynamic": R.dynamic_command_word(command),
        "allow_blocker": R.allow_blocker(command),
        "verdicts": _verdicts(command),
    }


def _other_tool_cases():
    cases = [
        ("fileops", {"op": "read", "path": "src/a.py"}), ("fileops", {"op": "write", "path": "x/.env"}),
        ("fileops", {"op": "grep", "path": "secrets/sub"}), ("fileops", {"op": "glob", "root": "src"}),
        ("fileops", {"operation": "delete", "path": "../out"}), ("fileops", {}),
        ("edit", {"path": "src/x.py"}), ("edit", {"path": "docs/a.md"}), ("edit", {"path": "C:\\w\\.env"}),
        ("edit", {"path": "/work/proj/src/../../etc/passwd"}), ("edit", {}),
        ("git", {"operation": "push"}), ("git", {"operation": "push", "branch": "--force"}),
        ("git", {"operation": "log"}), ("git", {"operation": "commit", "message": "m"}),
        ("webfetch", {"url": "https://docs.python.org/3/"}), ("webfetch", {"url": "https://evil.org/docs.python.org"}),
        ("webfetch", {"url": "https://u:p@sub.docs.python.org:443/x"}), ("websearch", {"query": "x"}),
        ("mcp__github__delete_repo", {}), ("mcp__github__list", {}), ("load_skill", {"name": "x"}),
        ("render_diagram", {}), ("unknown", {}),
    ]
    cfg = dict(CONFIG, deny=CONFIG["deny"] + ["fileops(read:secrets/**)"])
    out = []
    for tool, args in cases:
        row = {"tool": tool, "args": args, "kind": R.classify(tool, args),
               "subjects": R._subjects(tool, args, WS), "exact": make(cfg).exact_rules(tool, args)}
        for mode in MODES:
            v = make(cfg).evaluate(tool, args, mode)
            row[mode] = [v.decision.name, v.kind, v.source, v.rule, v.reason]
        out.append(row)
    return out


def _glob_cases():
    pats = ["*", "**", "**/x", "a/*", "a/**/b", "?", "[ab]", "[!a]", "[", "[]]", "x*y", "a\\b", "*.py"]
    texts = ["", "x", "a/b", "a/x/b", "a/b/c", "b", "]", "[", "xy", "x/y", "a\\b", "m.py", "d/m.py"]
    return [[p, t, R._glob_match(p, t, path=True), R._glob_match(p, t, path=False), R._cmd_match(p + " *", t)]
            for p in pats for t in texts]


def build_golden():
    return {
        "hand": {c: snapshot(c) for c in HAND},
        "fuzz": {c: snapshot(c) for c in fuzz_corpus()},
        "tools": _other_tool_cases(),
        "glob": _glob_cases(),
        "normalize": [[p, R.normalize_path(p, w)] for w in ("/work/proj", "c:\\w", "") for p in
                      ("a", "./a/../b", "/work/proj", "/work/proj/x", "c:/w/x", "\\\\srv\\s", "", "//a//b")],
    }


def _load_golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _jsonable(value):
    return json.loads(json.dumps(value))


@pytest.mark.parametrize("section", ["hand", "fuzz"])
def test_golden_bash_corpus(section):
    golden = _load_golden()[section]
    commands = HAND if section == "hand" else fuzz_corpus()
    assert list(golden) == list(dict.fromkeys(commands))
    diffs = [c for c in golden if _jsonable(snapshot(c)) != golden[c]]
    assert diffs == []


def test_golden_other_tools_glob_and_paths():
    golden = _load_golden()
    assert _jsonable(_other_tool_cases()) == golden["tools"]
    assert _jsonable(_glob_cases()) == golden["glob"]
    assert _jsonable(build_golden()["normalize"]) == golden["normalize"]


if __name__ == "__main__" and "--regenerate" in sys.argv:
    data = build_golden()
    lines = [f" {json.dumps(k)}: {json.dumps(v, ensure_ascii=False, separators=(',', ':'))}" for k, v in data.items()]
    GOLDEN.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    print(f"wrote {GOLDEN}")
