# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Ctrl+C handling around one agent request (split out of ``loop.py``)."""

from __future__ import annotations

import contextlib
import signal
import threading
from typing import Any, Iterator


def _set_handler(handler: Any) -> Any:
    return signal.signal(signal.SIGINT, handler)


@contextlib.contextmanager
def sigint_scope(loop: Any) -> Iterator[None]:
    """Install ``loop._handle_interrupt`` as the SIGINT handler for one request and restore the previous handler
    afterwards, so between requests Ctrl+C keeps its default meaning (prompt, ``!`` commands). Does nothing for a
    loop that does not own Ctrl+C (sub-agent, embedder) or off the main thread."""
    loop._sigint_count = 0
    if not (loop._owns_sigint and threading.current_thread() is threading.main_thread()):
        yield
        return
    previous = _set_handler(loop._handle_interrupt)
    try:
        yield
    finally:
        _set_handler(previous if previous is not None else signal.SIG_DFL)
