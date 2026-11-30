# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``Gateway.stream``: streaming through the gateway with fallback before the first chunk (rexlib design 2.1).

    for chunk in gateway.stream("large", ChatRequest([ChatMessage.user("hi")])):
        print(chunk.content or "", end="")

Rules (the 2.1 "Streaming" bullet):

- The cap is checked before dispatch, as for ``complete`` (``CostCapExceeded``, one ``refused`` event).
- Fallback and cooldown only BEFORE the first chunk that carries output (text, a tool call, a reasoning field) is
  passed to the caller: until then the chunks are held back (an OpenAI stream starts with an empty
  ``role``-only chunk), and a retryable failure cools the model down and tries the next one, as ``complete``
  does. Once output has been passed on, an upstream failure ends the stream with ``StreamInterrupted`` (a
  ``ProviderError`` with the upstream kind and status, the text passed on so far in ``partial``, the model id
  in ``model``, the upstream error as ``__cause__``) and a retryable one cools the model down; never a silent
  switch mid-answer (the caller would get two half answers).
- Cost and audit at the end of each attempt that got past the first chunk (``streamed: true``): from the usage
  the stream sent, else estimated from the characters seen at the model's price (``estimated: true``). This
  holds for a stream that completes (outcome ``ok``), breaks (``error``) or is abandoned by its consumer
  (``abandoned``: the generator was closed, or ``KeyboardInterrupt`` / another exception arrived while
  streaming; the upstream response is closed first). A failure before the first chunk costs nothing and is
  audited as ``error`` (as in ``complete``).
- A ledger failure at the end of a complete stream raises ``LedgerError`` (accounting fails closed; the answer
  was already passed on, so ``completion`` is None); at the end of a broken or abandoned stream it is reported to
  ``notice`` and the original outcome (the ``StreamInterrupted``, the interrupt) is not hidden.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from rexlib.messages import ChatCompletion, ChatCompletionChunk, Usage
from rexlib.providers.base import ChatRequest
from rexlib.providers.errors import ProviderError
from rexlib.storage import StorageError

from .attempts import Attempt, exhausted, prepare, show
from .audit import ABANDONED, ERROR, OK
from .costs import LedgerError, estimate_usage

if TYPE_CHECKING:
    from .router import Gateway


class StreamInterrupted(ProviderError):
    """A gateway stream failed after output had been passed to the caller. ``partial`` is the text passed on,
    ``model`` the model id that was streaming; kind, status, ``retry_after`` and ``detail`` are the upstream
    error's (the ``__cause__``). No other model was tried: the caller decides whether to ask again."""

    def __init__(self, error: ProviderError, partial: str, model: str) -> None:
        super().__init__(f"the stream from {model!r} broke after {len(partial)} characters: {error}",
                         kind=error.kind, status=error.status, retry_after=error.retry_after, detail=error.detail)
        self.partial = partial
        self.model = model


def stream_target(gateway: Gateway, target: str, scope: str, order: list[str],
                  request: ChatRequest) -> Iterator[ChatCompletionChunk]:
    """The chunks of the first model of ``order`` that starts streaming (see the module docstring)."""
    failures: list[tuple[str, ProviderError]] = []
    for model_id in order:
        attempt = Attempt(target, scope, gateway.config.models[model_id], request, gateway.options.monotonic())
        relay = _Relay(gateway, attempt)
        try:
            head = relay.open()
        except ProviderError as exc:
            gateway._audit(attempt, ERROR, status=exc.status, error=exc.kind, streamed=True)
            if not exc.retryable:
                raise
            gateway._cool_down(model_id, exc)
            failures.append((model_id, exc))
            continue
        yield from relay.run(head)
        return
    raise exhausted(target, failures)


def _has_output(chunk: ChatCompletionChunk) -> bool:
    return any(value for key, value in chunk.delta.items() if key != "role")


def _check(chunk: ChatCompletionChunk) -> ChatCompletionChunk:
    if chunk.error:
        raise ProviderError(f"error in the stream: {chunk.error}", kind=ProviderError.BAD_RESPONSE)
    return chunk


class _Relay:
    """One model's stream for one call: held-back head, relayed chunks, what was seen, cost and audit at the end."""

    def __init__(self, gateway: Gateway, attempt: Attempt) -> None:
        self.gateway = gateway
        self.attempt = attempt
        self.upstream: Iterator[ChatCompletionChunk] | None = None
        self.text: list[str] = []
        self.other: list[str] = []  # tool call names and arguments, reasoning fields: counted for the estimate
        self.usage: Usage | None = None
        self.finished = False

    def open(self) -> list[ChatCompletionChunk]:
        """Read up to and including the first chunk with output (all of a stream that has none). A
        ``ProviderError`` leaves for the fallback; any other exception (Ctrl-C) settles the attempt as abandoned."""
        head: list[ChatCompletionChunk] = []
        try:
            provider = self.gateway._providers[self.attempt.model.id]
            self.upstream = iter(provider.stream(prepare(self.attempt.model, self.attempt.request)))
            for chunk in self.upstream:
                head.append(self._note(_check(chunk)))
                if _has_output(chunk):
                    return head
            self.finished = True
            return head
        except ProviderError:
            self._close()
            raise
        except BaseException:
            self._close()
            self._settle(ABANDONED)
            raise

    def run(self, head: list[ChatCompletionChunk]) -> Iterator[ChatCompletionChunk]:
        try:
            yield from head
            if not self.finished and self.upstream is not None:
                for chunk in self.upstream:
                    yield self._note(_check(chunk))
        except ProviderError as exc:
            self._close()
            if exc.retryable:
                self.gateway._cool_down(self.attempt.model.id, exc)
            self._settle(ERROR, exc)
            raise StreamInterrupted(exc, "".join(self.text), self.attempt.model.id) from exc
        except BaseException:  # GeneratorExit (the consumer closed the stream), KeyboardInterrupt, ...
            self._close()
            self._settle(ABANDONED)
            raise
        self._close()
        self._settle(OK)

    def _note(self, chunk: ChatCompletionChunk) -> ChatCompletionChunk:
        for key, value in chunk.delta.items():
            if key == "content" and isinstance(value, str):
                self.text.append(value)
            elif key != "role" and value:
                self.other.append(value if isinstance(value, str) else json.dumps(value, default=str))
        self.usage = chunk.token_usage or self.usage
        return chunk

    def _close(self) -> None:
        close = getattr(self.upstream, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - closing a broken upstream must not hide the real outcome
                pass

    def _settle(self, outcome: str, error: ProviderError | None = None) -> None:
        """Record the cost of the attempt and audit it (``streamed: true``)."""
        gateway, attempt = self.gateway, self.attempt
        usage, estimated = self.usage, self.usage is None
        if usage is None:
            message = {"role": "assistant", "content": "".join(self.text), "other": "".join(self.other)}
            seen = ChatCompletion(id="", model="", created=0, choices=[{"index": 0, "message": message}])
            usage = estimate_usage(attempt.request, seen)
        price = gateway.prices.price(attempt.model.id)
        fields: dict[str, Any] = {
            "estimated": estimated, "priced": price is not None, "streamed": True, "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens, "cache_read_tokens": usage.cache_read_tokens,
            "cache_write_tokens": usage.cache_write_tokens, "status": error.status if error else None}
        try:
            entry = gateway.meter.charge(attempt.scope, usage, price, model=attempt.model.id, target=attempt.target,
                                         estimated=estimated, streamed=True)
        except StorageError as exc:
            gateway._audit(attempt, outcome, error=ProviderError.STORAGE, **fields)
            if outcome == OK:
                raise LedgerError(f"the stream of {attempt.model.id!r} was passed on but its cost could not be "
                                  f"recorded ({type(exc).__name__})") from exc
            gateway._report(f"cost of the {outcome} stream of {show(attempt.model.id)} lost: the cost ledger "
                            f"failed ({type(exc).__name__})")
            return
        gateway._audit(attempt, outcome, error=error.kind if error else None, usd=entry["usd"], **fields)
