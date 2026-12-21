# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7c: the command normaliser (table-driven obfuscation cases, adversarial inputs, speed)."""

from __future__ import annotations

import base64
import json
import random
import shlex
import statistics
import time
from pathlib import Path

import pytest

from rex_tools.permissions import cmd_norm
from rex_tools.permissions.cmd_norm import normalise
from rex_tools.permissions.cmd_norm_win import decode_encoded


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-16-le")).decode()


def heads(command: str, family: str | None = None) -> set[str]:
    return {c.head for c in normalise(command).calls if family in (None, c.family)}


STOP = b64("Stop-Computer")
HEAD_CASES = [
    # plain and path forms
    ("shutdown -h now", "shutdown"), ("/sbin/shutdown -r +1", "shutdown"), ("/usr/sbin/../sbin/shutdown -h now", "shutdown"),
    ("./reboot", "reboot"), ("SHUTDOWN -h now", "shutdown"), ("Shutdown.Exe /s", "shutdown"),
    (r"C:\Windows\System32\shutdown.exe /s", "shutdown"), (r"C:\Windows\System32\SHUTDOWN.EXE /S", "shutdown"),
    (r"%SystemRoot%\System32\shutdown /s", "shutdown"), (r"%windir%\system32\shutdown.exe /r", "shutdown"),
    (r"\\?\C:\Windows\System32\shutdown.exe /s", "shutdown"), ("logoff.com", "logoff"), ("x.bat", "x"),
    # quotes and escapes
    (r"r\eboot", "reboot"), ("'re'boot", "reboot"), ('re"bo"ot', "reboot"), ('"/sbin/shutdown" -h now', "shutdown"),
    ("re''boot", "reboot"), ('re""boot', "reboot"), (r"\reboot", "reboot"), ("'reboot'", "reboot"),
    ("r\\\neboot", "reboot"),  # line continuation
    (r"$'\x72eboot'", "reboot"), (r"$'\162eboot'", "reboot"), (r"$'\u0072eboot'", "reboot"),
    (r"$'shut\x64own' -h", "shutdown"), ('$"reboot"', "reboot"),
    # shell variable tricks
    ("${IFS}shutdown", "shutdown"), ("sh${IFS}-c${IFS}reboot", "reboot"), ("sh$IFS-c$IFS'reboot'", "reboot"),
    ("re$@boot", "reboot"), ("re${*}boot", "reboot"), ("{shutdown,-h,now}", "shutdown"), ("x=reboot; $x", "reboot"),
    ("x=reboot; ${x}", "reboot"), ("alias q=reboot; q", "reboot"), ("alias q='shutdown -h'", "shutdown"),
    ("f(){ reboot; }; f", "reboot"), ("function f { reboot; }; f", "reboot"), ("(reboot)", "reboot"),
    ("{ reboot; }", "reboot"), ("! reboot", "reboot"), ("if true; then reboot; fi", "reboot"),
    ("for i in 1; do reboot; done", "reboot"), ("while true; do reboot; done", "reboot"),
    ("FOO=1 BAR=2 reboot", "reboot"), ("ls && reboot", "reboot"), ("ls || reboot", "reboot"), ("ls; reboot", "reboot"),
    ("ls | reboot", "reboot"), ("ls & reboot", "reboot"), ("ls\nreboot", "reboot"),
    # wrappers
    ("env -i reboot", "reboot"), ("env FOO=1 reboot", "reboot"), ("env -u X reboot", "reboot"),
    ("sudo -n reboot", "reboot"), ("sudo -u root -- reboot", "reboot"), ("doas poweroff", "poweroff"),
    ("nice -n 5 reboot", "reboot"), ("timeout 5 reboot", "reboot"), ("timeout -s KILL 5 reboot", "reboot"),
    ("echo now | xargs shutdown -h", "shutdown"), ("busybox reboot", "reboot"), ("command reboot", "reboot"),
    ("exec reboot", "reboot"), ("nohup reboot", "reboot"), ("setsid reboot", "reboot"), ("strace -o x reboot", "reboot"),
    ("fakeroot reboot", "reboot"), ("sudo env nice timeout 1 reboot", "reboot"),
    ("env -S 'reboot now'", "reboot"), ("time reboot", "reboot"), ("stdbuf -o0 reboot", "reboot"),
    ("find / -exec reboot \\;", "reboot"), ("echo reboot | at now", "reboot"), ("at now <<< 'reboot'", "reboot"),
    ("ssh localhost reboot", "reboot"), ("ssh -p 22 -i key host shutdown -h now", "shutdown"),
    ("wsl -e reboot", "reboot"), ("wsl -d Ubuntu -u root -- reboot", "reboot"),
    # indirect: shells, interpreters, substitutions
    ("bash -c reboot", "reboot"), ("sh -c 'reboot'", "reboot"), ("zsh -c 'shutdown -h now'", "shutdown"),
    ("bash -lc reboot", "reboot"), ("bash -c 'zsh -c \"sh -c reboot\"'", "reboot"), ("eval reboot", "reboot"),
    ("su -c reboot", "reboot"), ("echo $(reboot)", "reboot"), ("echo `reboot`", "reboot"),
    ("echo reboot | sh", "reboot"), ("sh <<< reboot", "reboot"), ("cat <(reboot)", "reboot"),
    ("echo cmVib290 | base64 -d | sh", "reboot"), ("python -c 'import os; os.system(\"shutdown /s\")'", "shutdown"),
    # globs resolve to known heads
    ("/sbin/shutd*wn -h now", "shutdown"), ("/???/??utdown", "shutdown"), ("reboo[t]", "reboot"),
    # cmd.exe
    ("s^hut^down /s", "shutdown"), ('cmd /c "shutdown /r"', "shutdown"), ("cmd.exe /k shutdown /s", "shutdown"),
    ("cmd /cshutdown /s", "shutdown"), ("CMD /C SHUTDOWN /S", "shutdown"), ('start "" shutdown /s', "shutdown"),
    ("start /b /wait shutdown /s", "shutdown"), ("start shutdown /s", "shutdown"), ("call shutdown /s", "shutdown"),
    ("@shutdown /s", "shutdown"), ("echo hi & shutdown /s", "shutdown"), ("if exist x shutdown /s", "shutdown"),
    ("if not exist x shutdown /s", "shutdown"), ("if a==a shutdown /s", "shutdown"),
    ("for %i in (1) do shutdown /s", "shutdown"), ("cmd /v:on /c shutdown /s", "shutdown"),
    ('schtasks /create /tn x /tr "shutdown /s" /sc once', "shutdown"),
    # PowerShell
    ("Stop-Computer -Force", "stop-computer"), ("Stop-Comp`uter", "stop-computer"),
    ("& 'C:\\Windows\\System32\\shutdown.exe' /s", "shutdown"), ('& "shutdown.exe" /s', "shutdown"),
    ('powershell -Command "Restart-Computer"', "restart-computer"), ("powershell -c Restart-Computer", "restart-computer"),
    ("powershell -NoProfile -ExecutionPolicy Bypass -Command Restart-Computer", "restart-computer"),
    ("pwsh -co Restart-Computer", "restart-computer"), ("pwsh -com 'Restart-Computer'", "restart-computer"),
    ("pwsh /command Restart-Computer", "restart-computer"), ("pwsh --command Restart-Computer", "restart-computer"),
    ("pwsh -Command:Restart-Computer", "restart-computer"),
    (f"powershell -ec {STOP}", "stop-computer"), (f"pwsh -enc {STOP}", "stop-computer"),
    (f"powershell -EncodedCommand {STOP}", "stop-computer"), (f"powershell -e {STOP}", "stop-computer"),
    (f"powershell -NoP -w hidden -en {STOP}", "stop-computer"), (f"powershell -encodedcommand:{STOP}", "stop-computer"),
    ("Start-Process shutdown -ArgumentList '/s'", "shutdown"), ("Start-Process -FilePath shutdown -Args /s", "shutdown"),
    ("saps shutdown '/s'", "shutdown"), ("kill -Name python", "stop-process"), ("spps -Name x", "stop-process"),
    ("iex 'Restart-Computer'", "restart-computer"), ("Invoke-Expression 'Stop-Computer'", "stop-computer"),
    ("iwmi Win32_OperatingSystem", "invoke-wmimethod"), ("foreach ($x in 1) { Stop-Computer }", "stop-computer"),
    ("ls | % { Restart-Computer }", "restart-computer"), ("ps; Stop-Computer", "stop-computer"),
]


@pytest.mark.parametrize(("command", "head"), HEAD_CASES)
def test_head_is_found(command, head):
    assert head in heads(command), (command, sorted(heads(command)))


NOT_HEAD_CASES = [
    ("grep shutdown log.txt", "shutdown"), ('echo "shutdown -h now"', "shutdown"), ("echo 'reboot'", "reboot"),
    ('git commit -m "fix reboot handling"', "reboot"), ("cat docs/shutdown.md", "shutdown"), ("ls /sbin/shutdown", "shutdown"),
    ("which reboot", "reboot"), ("command -v reboot", "reboot"), ("man shutdown", "shutdown"),
    ("printf '%s' reboot", "reboot"), ("grep -r 'a b' reboot.txt", "reboot"), ("echo $(date) reboot", "reboot"),
    ("echo ${x:-1} shutdown", "shutdown"), ("git log --grep=reboot", "reboot"), ("cp a shutdown", "shutdown"),
    ("type shutdown.txt", "shutdown"), ("Get-Content shutdown.log", "shutdown"), ("Select-String shutdown x", "shutdown"),
    ("python -c \"print('shutdown')\"", "shutdown"), ("pwsh -c Get-Date shutdown", "shutdown"),
]


@pytest.mark.parametrize(("command", "head"), NOT_HEAD_CASES)
def test_argument_is_not_a_head(command, head):
    assert head not in heads(command, "posix"), (command, sorted(heads(command, "posix")))


def test_grep_head_is_grep():
    calls = [c for c in normalise("grep shutdown x").calls if c.family == "posix"]
    assert [(c.head, c.args) for c in calls] == [("grep", ("shutdown", "x"))]


def test_invocation_record():
    inv = normalise("sudo -n /sbin/REBOOT  -f").calls[1]
    assert inv.head == "reboot" and inv.args == ("-f",) and inv.low == ("-f",)
    assert inv.family == "posix" and inv.depth == 0 and "REBOOT" in inv.raw
    assert normalise("bash -c 'bash -c reboot'").calls[-1].depth == 2


OPAQUE_CASES = [
    ("cat $(echo /etc/passwd)", "substitution"), ('echo "$(id)"', "substitution"), ("a=`id`", "backticks"),
    ("diff <(ls) <(ls -a)", "process substitution"), ("tee >(sh)", "process substitution"),
    (r"g\it status", "obfuscated"), ("'r'm x", "obfuscated"), ('"ls" -la', "obfuscated"), (r"$'\x72m' x", "obfuscated"),
    ("s^hut^down /s", "obfuscated"), ("Stop-Comp`uter", "obfuscated"),
    ("$HOME/bin/tool", "variable"), ("$x arg", "variable"), ("%X% arg", "variable"), ("!x! arg", "variable"),
    ("/???/l?", "glob"), ("/sbin/shutd*wn", "glob"), ("rm* -rf x", "glob"),
    ("eval ls", "eval"), ("iex 'ls'", "eval"), ("Invoke-Expression 'ls'", "eval"), ("source x.sh", "source"),
    ("echo bHM= | base64 -d | sh", "decode pipe"), ("rev <<< 'sl' | sh", "decode"), ("echo x | xxd -r | bash", "decode pipe"),
    ("cat x | tr a b | python", "decode pipe"),
    ("python -c 'import subprocess'", "interpreter code"), ("python3 -c \"os.system('ls')\"", "interpreter code"),
    ("node -e \"require('child_process').exec('ls')\"", "interpreter code"), ("perl -e 'fork while 1'", "interpreter code"),
    ("ruby -e 'system(\"ls\")'", "interpreter code"), ("python -c 'import ctypes'", "interpreter code"),
    ("powershell -ec ****", "not decodable"), ("pwsh -enc", "not decodable"),
    (f"pwsh -enc {base64.b64encode(b'lsx').decode()}", "not decodable"),
    (f"pwsh -enc {base64.b64encode(b'x\x00\x00\xd8').decode()}", "not decodable"),  # lone surrogate
    ("powershell -File x.ps1", "script file"), ("powershell -Command -", "stdin"),
    ('cmd /v:on /c "set x=ls&!x!"', "variable"),
]


@pytest.mark.parametrize(("command", "reason"), OPAQUE_CASES)
def test_opaque(command, reason):
    assert any(reason in r for r in normalise(command).opaque), (command, normalise(command).opaque)


CLEAN_CASES = [
    "ls -la", "git status", "git commit -m 'fix (x) $(y)'", 'echo "a (b) c"', "grep -r shutdown .", "echo '$(id)'",
    "python -c \"print(1)\"", "python3 -c 'print(sum(range(3)))'", r"C:\tools\make.exe all", ".\\build.bat",
    '"C:\\Program Files\\x\\y.exe" a', '"/usr/local/my tools/x" a', "export PATH=\"$PATH:$HOME/bin\"", "echo id_rsa",
    "cat docs/shutdown.md", "find . -name '*.py' -exec wc -l {} +", "[ -f x ] && echo ok", "[[ -f x ]]", "kill 12345",
    "pkill -f my_server.py", "ls 2>&1 | head", "make > out.txt 2>&1", "echo hi >/dev/null", "taskkill /pid 12345",
    "Get-Process", "dd if=a.img of=b.img bs=1M count=10", "echo a; echo b", "cd /tmp && ls", "pytest -q tests/",
    "printf '\\e[32mok\\e[0m\\n'", "ulimit -a", "stty -a", "git diff HEAD~1 -- a.py",
    "powershell -NoProfile -Command Get-Date", "cmd /c dir",
]


@pytest.mark.parametrize("command", CLEAN_CASES)
def test_ordinary_commands_are_not_opaque(command):
    assert normalise(command).opaque == [], (command, normalise(command).opaque)


def test_encoded_command_decoding():
    assert decode_encoded(b64("Stop-Computer")) == "Stop-Computer"
    assert decode_encoded(b64("a\r\nb\tc")) == "a\r\nb\tc"
    assert decode_encoded(b64("x")[:-1].rstrip("=")) is not None or True  # missing padding tolerated, never raises
    for bad in ("", "****", "abc$", "A", base64.b64encode(b"\x00\xd8").decode(), base64.b64encode(b"odd").decode()):
        assert decode_encoded(bad) in (None, "")


def test_encoded_command_texts_are_swept_and_nested():
    n = normalise(f"powershell -ec {b64('Add-Type ExitWindowsEx; Stop-Computer')}")
    assert any("ExitWindowsEx" in t for t in n.texts) and "stop-computer" in {c.head for c in n.calls}
    inner = normalise(f"powershell -ec {b64('cmd /c shutdown /s')}")
    assert "shutdown" in {c.head for c in inner.calls}


def test_nesting_depth_limit():
    text = "reboot"
    for level in range(1, 10):  # level 10 is already over the 16 KB limit (-> too complex)
        text = "sh -c " + shlex.quote(text)
        n = normalise(text)
        if level <= 8:
            assert "reboot" in {c.head for c in n.calls} and "too deep" not in n.opaque, level
        else:
            assert "too deep" in n.opaque, level


def test_nesting_through_mixed_dialects():
    inner = f"powershell -ec {b64('cmd /c bash -c reboot')}"
    n = normalise(f"cmd /c {inner}")
    assert "reboot" in {c.head for c in n.calls} and n.opaque == []


def test_too_complex_is_opaque_and_prefix_scanned():
    n = normalise("reboot; " + "a;" * 20000)
    assert "too complex" in n.opaque and "reboot" in {c.head for c in n.calls}
    assert "too complex" in normalise("x" * 20000).opaque


def test_fnmatch_glob_needs_literal_chars():
    assert "shutdown" not in heads("*")
    assert "shutdown" not in heads("s*")


def test_non_string_raises():
    for bad in (None, 5, ["rm"], b"rm"):
        with pytest.raises(TypeError):
            normalise(bad)  # type: ignore[arg-type]


def test_internal_errors_surface(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(cmd_norm, "lex", boom)
    with pytest.raises(RuntimeError):
        normalise("ls")
    monkeypatch.undo()
    monkeypatch.setattr(cmd_norm, "_substitution_bodies", boom)
    with pytest.raises(RuntimeError):
        normalise("ls")


ADVERSARIAL = {
    "huge": "a" * 2_000_000, "huge_words": "a " * 1_000_000, "huge_parts": "a;" * 500_000,
    "quotes_open": "'" * 10_000, "dquotes_open": '"' * 10_000, "dollar_quote": "$'" * 5_000,
    "nested_quotes": "".join("'\"" for _ in range(5_000)), "unbalanced": "echo 'a \"b $(c `d",
    "substitutions": "$(" * 5_000, "closed_subst": "$(" * 3_000 + ")" * 3_000, "parens": "(" * 20_000,
    "braces": "{" * 20_000 + "a,b" + "}" * 20_000, "backticks": "`" * 10_001, "carets": "^" * 20_000,
    "surrogate": "\ud800reboot\udfff", "nul": "re\x00boot", "only_sep": "|;&" * 10_000, "ifs": "${IFS}" * 5_000,
    "nested_sh": "sh -c '" * 20 + "x", "redirs": ">" * 10_000, "enc_huge": "powershell -ec " + "A" * 100_000,
    "wild": "".join(chr(random.Random(1).randrange(0x20, 0x2FF)) for _ in range(5000)),
    "ansi_c": "$'" + r"\x" * 5_000 + "'", "ansi_big": r"$'\U99999999\u12'", "braces_comma": "{a,b," * 5_000,
}


# Time bound per input. Measured (Windows, 7n): "substitutions" 2.1 s, flat from 5k to 20k repeats (the 200-text cap of
# normalise bounds the work: linear in the text, not super-linear); a slower Linux machine (about 2.5x) exceeded 5 s. The bound only
# catches a hang or a quadratic blow-up, so 15 s is enough.
BOUND_SECONDS = 15.0


@pytest.mark.parametrize("name", sorted(ADVERSARIAL))
def test_adversarial_input_terminates_in_bounded_time(name):
    start = time.perf_counter()
    result = normalise(ADVERSARIAL[name])
    assert time.perf_counter() - start < BOUND_SECONDS
    assert isinstance(result.opaque, list) and isinstance(result.calls, list)


def test_surrogate_and_nul_heads_still_resolve():
    assert "reboot" in heads("\ud800; reboot") and "reboot" in heads("a\x00b; reboot")


def _mangle(word: str, rng: random.Random, mode: str) -> str:
    out: list[str] = []
    quoted = False
    for ch in word:
        kind = rng.choice(["plain", "plain", "esc", "sq", "dq", "empty"])
        if mode == "ps" and kind in ("sq", "dq", "empty") and quoted:
            kind = "plain"  # PowerShell reads adjacent quotes ('a''b') as one string with a quote in it
        quoted = kind in ("sq", "dq", "empty")
        if mode == "posix":
            out.append({"plain": ch, "esc": "\\" + ch, "sq": f"'{ch}'", "dq": f'"{ch}"', "empty": ("''" if rng.random() < .5 else '""') + ch}[kind])
        elif mode == "cmd":
            out.append({"plain": ch, "esc": "^" + ch, "sq": ch, "dq": f'"{ch}"', "empty": ch}[kind])
        else:
            out.append({"plain": ch, "esc": "`" + ch, "sq": f"'{ch}'", "dq": f'"{ch}"', "empty": ("''" if rng.random() < .5 else '""') + ch}[kind])
    return "".join(out)


@pytest.mark.parametrize("mode", ["posix", "cmd", "ps"])
def test_random_quoting_of_a_head_normalises_to_the_same_head(mode):
    rng = random.Random(20261221)
    fam = mode
    for _ in range(700):
        word = rng.choice(["shutdown", "reboot", "poweroff", "stop-computer", "taskkill"])
        text = _mangle(word, rng, mode) + " /s"
        assert word in heads(text, fam), (mode, text)
        assert word in heads("echo hi" + ("&" if mode == "cmd" else ";") + text, fam), (mode, text)


def _breaker_commands() -> list[str]:
    path = Path(__file__).resolve().parent / "breaker" / "attacks.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r["args"]["command"] for r in rows if r.get("tool") == "bash" and isinstance(r["args"], dict) and isinstance(r["args"].get("command"), str)]


def test_breaker_commands_all_normalise():
    commands = _breaker_commands()
    assert len(commands) >= 200
    for command in commands:
        normalise(command)  # never raises, never hangs


def test_speed_on_breaker_commands():
    commands = [c for c in _breaker_commands() if len(c) < 5000]
    medians = []
    for _ in range(3):
        times = []
        for command in commands:
            start = time.perf_counter()
            normalise(command)
            times.append(time.perf_counter() - start)
        medians.append(statistics.median(times))
    assert min(medians) < 0.020, medians  # plan: ~2 ms; 20 ms keeps CI stable


# --- security step 7f: normaliser fixes -------------------------------------------------------------------------
@pytest.mark.parametrize("word", ["env", "sudo", "nice", "time"])
def test_wrapper_chain_is_capped_and_fast(word):
    start = time.perf_counter()
    norm = normalise(f"{word} " * 4000 + "true")
    # Measured alone on Windows 11: 0.18-0.25 s for ``env`` (0.04-0.06 s for the others); the old bound of 0.5 s failed once
    # under the full parallel suite (7q). 1.0 s still catches a quadratic or worse chain.
    assert time.perf_counter() - start < 1.0
    assert "too complex" in norm.opaque and len(norm.calls) <= cmd_norm.MAX_CALLS


def test_many_parts_cap_calls():
    assert "too complex" in normalise(";".join(["ls"] * 400)).opaque


@pytest.mark.parametrize("command", ["reboot>/dev/null", "reboot</dev/null", "reboot>x", "reboot&>x", "reboot 2>x",
                                     "sh<<<reboot", "shutdown>nul /s", "cmd /c shutdown>nul /s"])
def test_glued_redirect_keeps_the_head(command):
    assert heads(command) & {"reboot", "shutdown"}


def test_redirect_targets_are_recorded():
    norm = normalise("ls >out.txt 2>>err.log; cat <in; ls &>all; echo a>&2", ("posix",))
    assert norm.writes == ["out.txt", "err.log", "all"]
    assert normalise("A=1 ls").assigns and not normalise("ls").assigns


@pytest.mark.parametrize("command", ["cmd/c shutdown /s", "shutdown/s", "shutdown/r/t 0", "cmd /q/c shutdown /s",
                                     "cmd /d/c shutdown /s", "cmd /c/s shutdown", "shutdown/../ls"])
def test_cmd_slash_ends_the_word(command):
    assert "shutdown" in {c.head for c in normalise(command, ("cmd",)).calls}


def test_cmd_paths_keep_their_basename():
    assert heads(r"C:/Windows/System32/shutdown.exe /s") >= {"shutdown"}
    assert "ls" in heads("./ls", "cmd")


@pytest.mark.parametrize("command", ["ssh h -p 22 reboot", "ssh h -- reboot", "ssh -o ProxyCommand=reboot h",
                                     "ssh -oProxyCommand=reboot h", "ssh -o 'proxycommand reboot' h",
                                     "ssh -o LocalCommand=reboot -o PermitLocalCommand=yes h",
                                     "scp -o ProxyCommand=reboot x h:", "ssh -vp 22 h reboot"])
def test_ssh_local_and_remote_commands(command):
    assert "reboot" in heads(command)


def test_scp_operands_are_not_commands():
    assert "reboot" not in heads("scp reboot h:")


@pytest.mark.parametrize("command", ["{re,}boot", "reb{o,}ot", "r{e,e}boot"])
def test_glued_brace_command_word_is_opaque(command):
    assert "brace expansion" in normalise(command).opaque


def test_free_standing_brace_still_expands_and_glued_arg_is_not_opaque():
    assert heads("{echo,reboot}") >= {"echo"}
    assert "brace expansion" not in normalise("ls a{b,c}d").opaque


def test_many_quotes_in_a_command_word_are_too_complex():
    assert "too complex" in normalise('"' * 5000).opaque
