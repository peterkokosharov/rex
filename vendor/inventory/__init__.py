# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""machine-inventory: what is on this machine and what can I use.

Standard library only. Public names are listed in ``__all__``; anything else is private.
"""

__version__ = "0.2.0"

from .db import DbError
from .findings import Finding, exit_code
from .migrations import LATEST_VERSION, migrate, open_db
from .requirements import check
from .seed import seed_file
from .snapshot import snapshot
from .store import save
from .versions import version_at_least

__all__ = ["__version__", "DbError", "Finding", "LATEST_VERSION", "check", "exit_code", "migrate", "open_db",
           "save", "seed_file", "snapshot", "version_at_least"]
