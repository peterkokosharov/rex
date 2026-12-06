# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Keep the user's terminal settings intact (stdlib only).

``snapshot()`` records the termios attributes of stdin at REPL start and returns a ``restore`` callable.
The REPL calls it after every command and at exit, so a program that changed the terminal (raw mode,
no output post-processing = the "staircase" effect) cannot leave it broken. A no-op on Windows, when
stdin is not a terminal, or when termios is missing.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable


def _noop() -> None:
    return None


def snapshot(stream: Any = None, termios_mod: Any = None) -> Callable[[], None]:
    """Return a callable that puts the terminal of ``stream`` (default stdin) back as it is now."""
    tm = termios_mod
    if tm is None:
        try:
            import termios as tm  # type: ignore[no-redef]
        except ImportError:  # Windows
            return _noop
    stream = stream if stream is not None else sys.stdin
    try:
        fd = stream.fileno()
        if not os.isatty(fd):
            return _noop
        saved = tm.tcgetattr(fd)
    except Exception:  # closed / replaced stream, termios.error
        return _noop

    def restore() -> None:
        import signal
        old = None
        sigttou = getattr(signal, "SIGTTOU", None)
        try:
            # A process in the background gets SIGTTOU (and stops) on tcsetattr: ignore it for the call.
            if sigttou is not None:
                old = signal.signal(sigttou, signal.SIG_IGN)
        except (ValueError, OSError):  # not the main thread
            old = None
        try:
            tm.tcsetattr(fd, tm.TCSADRAIN, saved)
        except Exception:
            pass
        finally:
            if old is not None:
                try:
                    signal.signal(sigttou, old)
                except (ValueError, OSError):
                    pass

    return restore
