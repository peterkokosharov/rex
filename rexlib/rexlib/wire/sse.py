# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Server-sent events (the ``text/event-stream`` format) as (event, data) pairs, with size limits.

Public source: WHATWG HTML, section 9.2 "Server-sent events" (parsing an event stream). Both streaming wires use
it: OpenAI Chat Completions (``data:`` events ending with ``data: [DONE]``) and Anthropic Messages (``event:`` +
``data:`` pairs). Input is the decoded lines of the HTTP body without their line ending (the HTTP backends split
on LF and drop a trailing CR; a line may still hold CR-only line breaks, which are split here too).

Rules (from the spec): a blank line ends an event; a line starting with ``:`` is a comment (keep-alive); a line
``name: value`` sets a field, one space after the colon is dropped; a line without a colon is a field with an
empty value; several ``data`` lines of one event are joined with LF; ``id`` and ``retry`` are read and ignored
(rexlib never reconnects a model stream: a second request would be a second, paid answer); an event without
data is not dispatched. An event still open when the body ends is dispatched too (servers that close without the
final blank line). Limits: one event's data over ``max_event_bytes`` or a whole body over ``max_total_bytes``
raises ``ProviderError`` (``bad_response``): no model sends that much, a broken or hostile server might.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from ..providers.errors import ProviderError

MAX_EVENT_BYTES = 4 * 1024 * 1024  # data of one event (one chunk of an answer)
MAX_STREAM_BYTES = 64 * 1024 * 1024  # a whole streamed answer


def _too_large(what: str, limit: int) -> ProviderError:
    return ProviderError(f"event stream {what} is larger than {limit} bytes", kind=ProviderError.BAD_RESPONSE)


def _field(line: str) -> tuple[str, str]:
    name, colon, value = line.partition(":")
    if colon and value.startswith(" "):
        value = value[1:]
    return name, value


class _Event:
    """The event being read: its name and data lines, with the byte count of the data."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.name = ""
        self.data: list[str] = []
        self.size = 0

    def add(self, line: str) -> None:
        name, value = _field(line)
        if name == "event":
            self.name = value.strip()
        elif name == "data":
            self.size += len(value.encode("utf-8")) + 1
            if self.size > self.max_bytes:
                raise _too_large("event", self.max_bytes)
            self.data.append(value)

    def take(self) -> tuple[str, str] | None:
        """The finished event (None when it has no data); the state is reset."""
        out = (self.name, "\n".join(self.data)) if self.data else None
        self.name, self.data, self.size = "", [], 0
        return out


def sse_events(lines: Iterable[str], *, max_event_bytes: int = MAX_EVENT_BYTES,
               max_total_bytes: int = MAX_STREAM_BYTES) -> Iterator[tuple[str, str]]:
    """(event name, data) for each event of the stream (name "" when the event has no ``event:`` field)."""
    event, total = _Event(max_event_bytes), 0
    for raw in lines:
        total += len(raw.encode("utf-8")) + 1
        if total > max_total_bytes:
            raise _too_large("body", max_total_bytes)
        for line in raw.rstrip("\r\n").split("\r"):
            if not line:
                finished = event.take()
                if finished is not None:
                    yield finished
            elif not line.startswith(":"):
                event.add(line)
    finished = event.take()
    if finished is not None:
        yield finished
