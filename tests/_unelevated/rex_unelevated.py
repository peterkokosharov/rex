# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""TEST HARNESS ONLY, never shipped (releases carry no tests/). The patch itself, imported by sitecustomize.py and by
the site-packages .pth (see install.py): it makes ``rexlib.privilege.is_elevated`` answer False, because GitHub's
windows-latest runner is an elevated Administrator and every child would otherwise exit 5. This is not an override:
the product reads no flag, variable or config for it; without this module on the path rex refuses."""
import importlib.abc
import os
import sys

_NAME = "rexlib.privilege"


class _Patch(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname != _NAME:
            return None
        sys.meta_path.remove(self)
        import importlib.util
        spec = importlib.util.find_spec(fullname)
        loader = spec.loader if spec else None
        if loader is None:
            return spec
        orig = loader.exec_module

        def exec_module(module):
            orig(module)
            module.is_elevated = lambda: False
        loader.exec_module = exec_module
        return spec


# Only the live test of the real check (tests/test_privilege.py) sets this, for its own child; nothing in the product reads it.
if os.environ.get("REX_HARNESS_REAL_PRIVILEGE") != "1" and not any(isinstance(f, _Patch) for f in sys.meta_path):
    sys.meta_path.insert(0, _Patch())
