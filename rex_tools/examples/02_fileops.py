# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Read and grep in a temporary folder with the local file tool, and see a secret path refused. No Docker needed."""

import os
import tempfile
from pathlib import Path

import _path  # noqa: F401  (checkout: puts rex_tools and rexlib on sys.path)
from rex_tools import create_fileops_tool
from rex_tools.permissions.secret_paths import touches_secret


class Settings(dict):
    """The smallest settings object the tools accept: get(key, default) and set(key, value)."""

    def set(self, key, value):
        self[key] = value


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        (root / "notes.txt").write_text("alpha\nbeta needle\ngamma\n", encoding="utf-8")
        (root / ".ssh").mkdir()
        (root / ".ssh" / "id_demo").write_text("needle in a fake key\n", encoding="utf-8")
        old = Path.cwd()
        os.chdir(root)  # the local tool is confined to the current folder
        try:
            config = Settings({"cli.unsafe_local_tools": True})  # run on this machine, not in the Docker guard
            tool = create_fileops_tool(config)
            print("read:", tool.execute(operation="read", path="notes.txt").splitlines())
            print("grep:", sorted(m["path"] for m in tool.execute(operation="grep", pattern="needle", path=".")["matches"]))
            print("outside:", _refused(tool, "../outside.txt"))
            print("secret name:", touches_secret("fileops", {"operation": "read", "path": ".ssh/id_demo"}))
            config["cli.skip_permissions"] = True  # permissions off: secret folders are still hidden
            hidden = create_fileops_tool(config)
            print("list (permissions off):", hidden.execute(operation="list", path=".", recursive=True))
            print("grep (permissions off):", [m["path"] for m in hidden.execute(operation="grep", pattern="needle", path=".")["matches"]])
        finally:
            os.chdir(old)


def _refused(tool, path: str) -> str:
    try:
        tool.execute(operation="read", path=path)
    except Exception as error:  # the tool says why in the message; only the kind is stable
        return type(error).__name__
    return "allowed"


if __name__ == "__main__":
    main()
