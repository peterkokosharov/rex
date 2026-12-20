# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""rex_mcp as a library: the three examples run end to end, load_servers, McpClient.connect, McpError."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import rex_mcp
from rex_mcp import McpClient, McpConfigError, McpError, McpServerConfig, load_servers, tool_result_text

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "rex_mcp" / "examples"
SERVER = str(EXAMPLES / "echo_server.py")


def run_example(name: str) -> str:
    done = subprocess.run([sys.executable, str(EXAMPLES / name)], capture_output=True, text=True, timeout=60,
                          cwd=str(EXAMPLES.parent), check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_example_call_a_tool():
    out = run_example("01_call_a_tool.py")
    assert "tool: echo - Return the text unchanged" in out and "add -> 5 (ok)" in out


def test_example_load_servers():
    out = run_example("02_load_servers.py")
    assert "servers: ['first', 'second']" in out
    assert "first -> hi from first" in out and "second -> hi from second" in out


def test_example_errors():
    out = run_example("03_errors.py")
    assert "cannot start:" in out and "fail -> this tool always fails | is_error = True" in out
    assert "bad file: True" in out


def test_connect_lists_plain_tools_and_calls():
    client = McpClient.connect(McpServerConfig(name="t", command=[sys.executable, SERVER]))
    try:
        tools = {t.name: t for t in client.list_tools()}
        assert set(tools) == {"echo", "add", "fail"}
        assert tools["echo"].read_only and not tools["add"].read_only
        assert tools["add"].input_schema["properties"]["a"] == {"type": "number"}
        assert tool_result_text(client.call_tool("echo", {"text": "x"})) == ("x", False)
    finally:
        client.close()


def test_connect_failure_is_an_mcp_error():
    config = McpServerConfig(name="broken", command=[sys.executable, "-c", "import sys; sys.exit(3)"])
    with pytest.raises(McpError) as info:
        McpClient.connect(config)
    assert "'broken' failed to start" in str(info.value)
    assert isinstance(info.value, RuntimeError)  # older callers catch RuntimeError


def test_load_servers_later_file_wins_and_disabled_is_left_out(tmp_path):
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    first.write_text(json.dumps({"mcpServers": {"x": {"command": "one"}, "y": {"command": "y", "disabled": True}}}))
    second.write_text(json.dumps({"mcpServers": {"x": {"command": "two", "args": ["--k"], "timeout": 7}}}))
    servers = load_servers([first, second])
    assert list(servers) == ["x"]
    assert servers["x"].command == ["two", "--k"] and servers["x"].timeout == 7.0


def test_load_servers_expands_variables_and_warns_once(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"mcpServers": {"w": {"url": "https://h/${PATHPART:-mcp}",
                                                    "headers": {"A": "${MISSING_TOKEN}"}}}}))
    seen: list[str] = []
    servers = load_servers([path], environ={}, warn=seen.append)
    assert servers["w"].transport == "http" and servers["w"].url == "https://h/mcp"
    assert servers["w"].headers == {"A": ""} and len(seen) == 1 and "MISSING_TOKEN" in seen[0]


@pytest.mark.parametrize("content", ["{not json", '{"nothing": 1}', '{"mcpServers": {"a__b": {"command": "x"}}}',
                                     '{"mcpServers": {"s": {"type": "sse", "url": "http://x"}}}'])
def test_load_servers_rejects_bad_files(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content)
    with pytest.raises(McpConfigError) as info:
        load_servers([path])
    assert isinstance(info.value, McpError) and isinstance(info.value, ValueError)


def test_version_matches_pyproject():
    text = (ROOT / "rex_mcp" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = {attr = "rex_mcp.models.__version__"}' in text and rex_mcp.__version__ == "0.1.0"


def test_zip_payload_lists_every_rex_mcp_file():
    import tomllib

    app = tomllib.loads((ROOT / "packaging" / "app.toml").read_text(encoding="utf-8"))
    listed = {f["src"]: f["dest"] for f in app["payload"]["file"] if f["src"].startswith("rex_mcp/")}
    package = ROOT / "rex_mcp" / "rex_mcp"
    wanted = {p.relative_to(ROOT).as_posix(): "rex_mcp/" + p.relative_to(package).as_posix()
              for p in package.glob("*.py")}
    wanted["rex_mcp/rex_mcp/py.typed"] = "rex_mcp/py.typed"
    assert listed == wanted


def test_library_wheel_builds_outside_the_repo(tmp_path):
    """The library's own pyproject builds a wheel (dev check; needs setuptools, no network)."""
    import importlib.util
    import shutil
    import zipfile

    if importlib.util.find_spec("setuptools") is None:
        pytest.skip("setuptools missing")
    src = tmp_path / "src"
    shutil.copytree(ROOT / "rex_mcp", src, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "build", "dist"))
    done = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index",
                           "-q", "-w", str(tmp_path / "dist"), str(src)], capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    (wheel,) = (tmp_path / "dist").glob("rex_mcp-0.1.0-*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    assert "rex_mcp/client.py" in names and "rex_mcp/py.typed" in names
    meta = zipfile.ZipFile(wheel).read(next(n for n in names if n.endswith("METADATA"))).decode()
    assert "Name: rex-mcp" in meta and "Requires-Dist: rexlib-py<0.10,>=0.9.0a1" in meta
    assert "License-Expression: MIT" in meta and "Author-email: Peter Kokosharov <peter.kokosharov@gmail.com>" in meta
