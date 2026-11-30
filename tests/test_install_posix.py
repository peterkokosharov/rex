# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""install.sh / uninstall.sh and the POSIX parts of scripts/install_ai_rex.py: wrapper, PATH hint, old-trace
cleanup, post-install check, shell record. Runs on Windows too (finders and subprocesses are faked)."""
import http.server
import io
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_ai_rex.py"
sys.path.insert(0, str(SCRIPT.parent))
import install_ai_rex as ir  # noqa: E402

sys.path.pop(0)

NO_DOCKER = {"which": lambda name: None}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _old_master_home(home: Path) -> None:
    _write(home / ".config/ai-rex/config.yaml", "agent:\n  context_window: 131072\n")
    _write(home / ".local/bin/ai-rex", "#!/bin/sh\nPYTHONPATH=/home/u/rex exec python3 -m runtime \"$@\"\n")
    _write(home / ".local/bin/ai-rex-acp", "#!/bin/sh\nexec ai-rex acp \"$@\"\n")
    _write(home / ".local/bin/rx", "#!/bin/sh\necho something else\n")
    _write(home / ".cache/ai-rex/x.bin", "x")
    _write(home / ".config/runtime/config.yaml", "x: 1\n")


# ------------------------------------------------------------------ old traces

def test_find_legacy_lists_old_master_traces(tmp_path):
    home = tmp_path / "home"
    _old_master_home(home)
    traces = {t.path: t for t in ir.find_legacy(home, None, **NO_DOCKER)}
    assert traces[home / ".config/ai-rex"].remove
    assert traces[home / ".cache/ai-rex"].remove
    assert traces[home / ".local/bin/ai-rex"].remove
    assert traces[home / ".local/bin/ai-rex-acp"].remove
    assert not traces[home / ".local/bin/rx"].remove  # content does not run ai-rex: left alone
    assert not traces[home / ".config/runtime"].remove  # generic name: listed only
    assert home / ".local/state/ai-rex" not in traces


def test_clean_legacy_asks_once_default_no(tmp_path):
    home = tmp_path / "home"
    _old_master_home(home)
    out = io.StringIO()
    assert ir.clean_legacy("ask", home, None, out=out, ask=lambda q: "", interactive=True, **NO_DOCKER) == []
    assert (home / ".config/ai-rex").is_dir() and "kept" in out.getvalue()
    assert ir.clean_legacy("ask", home, None, out=io.StringIO(), interactive=False, **NO_DOCKER) == []
    assert (home / ".local/bin/ai-rex").exists()
    questions = []
    removed = ir.clean_legacy("ask", home, None, out=io.StringIO(), interactive=True,
                              ask=lambda q: questions.append(q) or "y", **NO_DOCKER)
    assert len(questions) == 1 and "[y/N]" in questions[0]
    assert set(removed) == {home / ".config/ai-rex", home / ".cache/ai-rex", home / ".local/bin/ai-rex",
                            home / ".local/bin/ai-rex-acp"}
    assert (home / ".local/bin/rx").exists() and (home / ".config/runtime").exists()


def test_clean_legacy_yes_and_list(tmp_path):
    home = tmp_path / "home"
    _old_master_home(home)
    assert ir.clean_legacy("list", home, None, out=io.StringIO(), **NO_DOCKER) == []
    assert (home / ".config/ai-rex").exists()
    assert len(ir.clean_legacy("yes", home, None, out=io.StringIO(), **NO_DOCKER)) == 4


def test_current_install_and_its_wrapper_are_not_traces(tmp_path):
    home = tmp_path / "home"
    dest = home / ".local/share/ai-rex"
    dest.mkdir(parents=True)
    (dest / ir.MARKER).write_text("x")
    ir.install_wrapper(dest, home / ".local/bin", out=io.StringIO())
    assert ir.find_legacy(home, dest, **NO_DOCKER) == []
    # seen from another install, the same folder is "another ai-rex install" and is removed as a whole
    other = {t.path: t for t in ir.find_legacy(home, tmp_path / "elsewhere", **NO_DOCKER)}
    assert other[dest].kind == "install" and other[home / ".local/bin/ai-rex"].remove


def test_old_folder_without_marker_at_the_default_dest_is_a_trace(tmp_path):
    home = tmp_path / "home"
    _write(home / ".local/share/ai-rex/old.txt", "x")
    traces = ir.find_legacy(home, tmp_path / "other", **NO_DOCKER)
    assert [t.path for t in traces] == [home / ".local/share/ai-rex"]


def test_docker_images_are_listed_never_removed(tmp_path):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        assert kw.get("stdin") == subprocess.DEVNULL and kw.get("timeout")
        return subprocess.CompletedProcess(cmd, 0 if cmd[-1] == "runtime/guard:latest" else 1, "", "")

    home = tmp_path / "home"
    home.mkdir()
    traces = ir.find_legacy(home, None, which=lambda n: "/usr/bin/docker", run=run)
    assert [(str(t.path), t.remove) for t in traces] == [("runtime/guard:latest", False)]
    assert ir.clean_legacy("yes", home, None, out=io.StringIO(), which=lambda n: "/usr/bin/docker", run=run) == []
    assert all(c[:3] == ["docker", "image", "inspect"] for c in calls)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra rights on Windows")
def test_symlink_wrapper_is_unlinked_not_followed(tmp_path):
    home = tmp_path / "home"
    target = _write(tmp_path / "repo/ai-rex", "#!/bin/sh\n")
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/ai-rex").symlink_to(target)
    assert len(ir.clean_legacy("yes", home, None, out=io.StringIO(), **NO_DOCKER)) == 1
    assert target.exists() and not (home / ".local/bin/ai-rex").is_symlink()


# ------------------------------------------------------------------ wrapper

def test_wrapper_quotes_the_path_and_foreign_file_is_kept(tmp_path):
    dest = tmp_path / "it's here" / "ai-rex"
    dest.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    foreign = _write(bin_dir / "ai-rex", "#!/bin/sh\necho mine\n")
    out = io.StringIO()
    wrapper = ir.install_wrapper(dest, bin_dir, out=out)
    text = wrapper.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/sh\n") and "\r" not in text
    assert ir.wrapper_target(wrapper) == str(dest.resolve())
    assert "exec '" in text and "'\"'\"'" in text  # shlex-quoted single quote
    assert (bin_dir / "ai-rex.before-install").read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"
    assert "kept it as" in out.getvalue()
    ir.install_wrapper(dest, bin_dir, out=io.StringIO())  # ours: replaced, no second backup
    assert not (bin_dir / "ai-rex.before-install.2").exists()
    assert ir.remove_wrapper(dest.resolve(), bin_dir) == [wrapper] and not wrapper.exists()
    assert foreign.with_name("ai-rex.before-install").exists()


def test_remove_wrapper_leaves_a_wrapper_of_another_install(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    ir.install_wrapper(b, tmp_path / "bin", out=io.StringIO())
    assert ir.remove_wrapper(a.resolve(), tmp_path / "bin") == []
    assert (tmp_path / "bin" / "ai-rex").exists()


def test_install_and_uninstall_with_bin_dir(tmp_path):
    dest, bin_dir = tmp_path / "apps" / "ai-rex", tmp_path / "bin"
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest), "--bin-dir", str(bin_dir)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert (bin_dir / "ai-rex").is_file() and (dest / ir.WRAPPER_RECORD).is_file()
    assert "wrapper:" in r.stdout
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--uninstall", str(dest)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert not dest.exists() and not (bin_dir / "ai-rex").exists()  # the recorded wrapper went too


def test_uninstall_legacy_only_keeps_dest(tmp_path):
    home = tmp_path / "home"
    _old_master_home(home)
    dest = tmp_path / "apps" / "ai-rex"
    assert subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest)], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=120).returncode == 0
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PATH=os.path.dirname(sys.executable))
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--uninstall", str(dest), "--legacy", "yes",
                        "--legacy-only"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                       env=env)
    assert r.returncode == 0, r.stderr
    assert dest.is_dir() and not (home / ".config/ai-rex").exists() and (home / ".local/bin/rx").exists()


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="POSIX sh paths")
def test_folder_uninstall_sh_removes_the_wrapper(tmp_path):
    dest, bin_dir = tmp_path / "ai-rex", tmp_path / "bin"
    assert subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest), "--bin-dir", str(bin_dir)],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=120).returncode == 0
    r = subprocess.run(["sh", str(dest / "uninstall.sh")], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert not dest.exists() and not (bin_dir / "ai-rex").exists()


# ------------------------------------------------------------------ PATH hint

def test_path_hint(tmp_path):
    home = tmp_path / "h"
    bin_dir = home / ".local" / "bin"
    on = {"PATH": os.pathsep.join(["/usr/bin", str(bin_dir)]), "SHELL": "/bin/bash", "HOME": str(home)}
    assert ir.path_hint(bin_dir, on, home) is None
    off = {"PATH": "/usr/bin", "HOME": str(home)}
    bash = ir.path_hint(bin_dir, dict(off, SHELL="/bin/bash"), home, platform="linux")
    assert "~/.bashrc" in bash and 'export PATH="$HOME/.local/bin:$PATH"' in bash
    assert "~/.zshrc" in ir.path_hint(bin_dir, dict(off, SHELL="/bin/zsh"), home, platform="darwin")
    assert "~/.bash_profile" in ir.path_hint(bin_dir, dict(off, SHELL="/bin/bash"), home, platform="darwin")
    assert "~/.profile" in ir.path_hint(bin_dir, dict(off, SHELL="/bin/sh"), home, platform="freebsd14")
    assert "fish_add_path" in ir.path_hint(bin_dir, dict(off, SHELL="/usr/bin/fish"), home)


def test_legacy_config_note(tmp_path):
    assert ir.legacy_config_note(tmp_path) is None
    _write(tmp_path / ".config/ai-rex/config.yaml", "x: 1\n")
    assert "NOT read" in ir.legacy_config_note(tmp_path)


# ------------------------------------------------------------------ post-install check

def test_health_url():
    assert ir.health_url("http://127.0.0.1:4000/v1") == "http://127.0.0.1:4000/health"
    assert ir.health_url("http://127.0.0.1:4000/") == "http://127.0.0.1:4000/health"
    assert ir.health_url("https://openrouter.ai/api/v1") == "https://openrouter.ai/api/health"
    assert ir.health_url("ftp://x") is None and ir.health_url("-") is None


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        code = 200 if self.path == "/health" else 404
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *a):
        pass


def test_probe_reachable_and_not(tmp_path):
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        port = server.server_address[1]
        ok, detail = ir.probe(f"http://127.0.0.1:{port}/v1")
        assert ok and "HTTP 200" in detail
        ok, detail = ir.probe(f"http://127.0.0.1:{port}/sub/v1")  # 404 still means a server is there
        assert ok and "404" in detail
    finally:
        server.shutdown()
        server.server_close()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    closed = s.getsockname()[1]
    s.close()
    ok, detail = ir.probe(f"http://127.0.0.1:{closed}/v1", timeout=2)
    assert not ok and f"127.0.0.1:{closed}/health" in detail


SHOW = """ai-rex settings (precedence: flag > env > rex.config > default)
  config file        /x/rex.config  (install folder)
  backend            kiko                                     [file /x/rex.config:30]
  base_url           http://127.0.0.1:4000/v1                 [file /x/rex.config:40]
"""


def test_post_check_probes_the_shown_base_url():
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0, SHOW, "")

    out = io.StringIO()
    ok = ir.post_check(Path("/x/ai-rex"), out=out, run=run, prober=lambda u: (False, f"{u}: refused"),
                       guard=lambda: "guard:     docker not found")
    assert not ok and seen["cmd"][-1] == "--show-config"
    assert seen["kw"]["stdin"] == subprocess.DEVNULL and seen["kw"]["timeout"]
    text = out.getvalue()
    assert "NOT reachable (http://127.0.0.1:4000/v1: refused)" in text and "127.0.0.1:4000" in text
    assert "guard:" in text


def test_post_check_never_raises():
    def run(cmd, **kw):
        raise OSError("no such file")

    out = io.StringIO()
    assert ir.post_check(Path("/x/ai-rex"), out=out, run=run, guard=None) is False
    assert "could not run ai-rex" in out.getvalue()


def test_guard_status():
    assert "docker not found" in ir.guard_status(which=lambda n: None)

    def run_with(found, err=""):
        return lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0 if cmd[-1] in found else 1, "", err)

    docker = lambda n: "/usr/bin/docker"  # noqa: E731
    assert "found" in ir.guard_status(docker, run_with({"ai-rex-guard:latest"}))
    old = ir.guard_status(docker, run_with({"runtime/guard:latest"}))
    assert "older image runtime/guard:latest" in old and "docker build -t ai-rex-guard:latest" in old
    assert "not built" in ir.guard_status(docker, run_with(set()))
    assert "permission denied" in ir.guard_status(docker, run_with(set(), "permission denied while trying"))


def test_guard_status_follows_the_configured_engine():
    """podman-only machine: the check asks podman, never says "docker not found" (review 2026-11-30)."""
    seen = []

    def run(cmd, **kw):
        seen.append(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    which = lambda n: "/usr/bin/podman" if n == "podman" else None  # noqa: E731
    assert "podman image ai-rex-guard:latest found" in ir.guard_status(which, run, engine="podman")
    assert seen == ["podman"]
    assert "podman not found" in ir.guard_status(lambda n: None, run, engine="podman")
    assert "docker not found" in ir.guard_status(which, run, engine="docker")


# ------------------------------------------------------------------ shell record (Linux / macOS / BSD)

def test_posix_tools_uses_shell_then_os_default():
    from ai_runtime_rex.runtime.shellsetup import posix_tools
    tools = posix_tools({"SHELL": "/usr/local/bin/zsh"}, isfile=lambda p: True, executable=lambda p: True)
    assert tools["shell"] == "bash" and tools["shell_path"] == "/usr/local/bin/zsh" and "zsh" in tools["shell_label"]
    bsd = posix_tools({"SHELL": "relative"}, platform="freebsd14", isfile=lambda p: p == "/bin/sh",
                      which=lambda n: None)
    assert bsd["shell_path"] == "/bin/sh" and "default" in bsd["shell_label"]


def test_setup_posix_records_and_keeps(tmp_path):
    from ai_runtime_rex.runtime.rexconfig import load
    from ai_runtime_rex.runtime.shellsetup import setup_posix
    shutil.copyfile(ROOT / "rex.config.example", tmp_path / "rex.config")
    fake = {"environ": {"SHELL": "/bin/bash"}, "isfile": lambda p: True, "executable": lambda p: True}
    setup_posix(tmp_path, out=io.StringIO(), **fake)
    assert load(tmp_path / "rex.config").tools["shell_path"].value == "/bin/bash"
    fake["environ"] = {"SHELL": "/bin/zsh"}
    setup_posix(tmp_path, keep_existing=True, out=io.StringIO(), **fake)
    assert load(tmp_path / "rex.config").tools["shell_path"].value == "/bin/bash"  # update keeps it


# ------------------------------------------------------------------ state stays in the install folder

def test_state_home_is_inside_the_install(tmp_path):
    dest = tmp_path / "ai-rex"
    assert subprocess.run([sys.executable, "-I", str(SCRIPT), str(dest)], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=120).returncode == 0
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "AI_REX_STATE_DIR")}
    env["PYTHONPATH"] = str(dest / "lib")
    code = ("from ai_runtime_rex.core.config.paths import state_home; "
            "from ai_runtime_rex.core.permissions.rules import store_path; "
            "print(state_home()); print(store_path('/w').parent)")
    r = subprocess.run([sys.executable, "-P", "-c", code], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=60, env=env, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.split()
    assert Path(lines[0]) == (dest / "state").resolve()
    assert Path(lines[1]) == (dest / "state" / "permissions").resolve()


def test_state_home_env_and_checkout(monkeypatch, tmp_path):
    from ai_runtime_rex.core.config import paths
    assert paths.state_home({"AI_REX_STATE_DIR": str(tmp_path)}) == tmp_path
    assert paths.state_home({}) == paths.config_dir()  # a checkout has no install folder


# ------------------------------------------------------------------ the shell scripts

SCRIPTS = ("install.sh", "uninstall.sh")


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_parse_with_sh_and_dash(name):
    for shell in ("sh", "dash"):
        if shutil.which(shell) is None:
            continue
        r = subprocess.run([shell, "-n", str(ROOT / name)], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=30)
        assert r.returncode == 0, f"{shell}: {r.stderr}"


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_have_no_bashisms(name):
    data = (ROOT / name).read_bytes()
    assert b"\r" not in data and data.startswith(b"#!/bin/sh\n")
    code = "\n".join(line for line in data.decode().splitlines() if not line.lstrip().startswith("#"))
    for pattern in (r"\[\[", r"\bfunction\b", r"(^|[;\s])local\s",r"\bsource\b", r"\$'", r"<<<", r"\becho -e\b",
                    r"\$\{[^}]*//", r"\bpushd\b", r"==", r"\$RANDOM", r"\bdeclare\b"):
        assert not re.search(pattern, code), f"{name}: bashism {pattern}"


@pytest.mark.parametrize("name", SCRIPTS)
def test_shellcheck_when_available(name):
    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck not installed")
    r = subprocess.run(["shellcheck", "-s", "sh", str(ROOT / name)], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout


def test_min_python_is_one_value_everywhere():
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    major = int(re.search(r"^MIN_MAJOR=(\d+)$", text, re.M).group(1))
    minor = int(re.search(r"^MIN_MINOR=(\d+)$", text, re.M).group(1))
    req = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["requires-python"]
    assert (major, minor) == ir.MIN_PYTHON and req == f">={major}.{minor}"


def test_uninstall_cmd_runs_the_python_uninstaller_with_legacy():
    data = (ROOT / "uninstall.cmd").read_bytes()
    assert b"\r\n" in data
    text = data.decode()
    code = "\n".join(line for line in text.splitlines() if not line.upper().startswith("REM"))
    assert "install_ai_rex.py\" --uninstall" in code and "--legacy" in code and "bash" not in code.lower()


def test_payloads_ship_the_runtime_package_and_example():
    app = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    assert "ai_runtime_rex" in app["payload"]["include"]
    assert {"src": "rex.config.example", "dest": "rex.config.example"} in app["payload"]["file"]
    deb = (ROOT / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
    assert '"$ROOT/ai_runtime_rex"' in deb and "rex.config.example" in deb
