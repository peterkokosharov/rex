# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Demo 17, gateway_streaming: the loop streams through a gateway class; the primary model is overloaded before
its first token, so the backup answers; the cost comes from the stream's final usage. Runs offline on
FakeProvider: for real models drop ``providers=`` and use presets with keys (``"preset": "anthropic"`` ...)."""

from rexlib import ChatMessage, Gateway, GatewayConfig, GatewayOptions, LoopHooks, ProviderError, RunOptions, Usage, run
from rexlib.testing import FakeProvider, reply

config = GatewayConfig.from_dict({
    "models": {"big": {"provider": "fake", "price": {"in": 3.0, "out": 15.0}},
               "backup": {"provider": "fake", "price": {"in": 0.5, "out": 1.5}}},
    "classes": {"large": ["big", "backup"]},
})
fakes = {"big": FakeProvider([ProviderError("overloaded", kind="server", status=529)]),
         "backup": FakeProvider([reply("Tokens arrive one piece at a time.", usage=Usage(12, 8))])}
events = []
with Gateway(config, GatewayOptions(providers=fakes, audit=events.append)) as gateway:
    result = run(gateway.provider("large"), [ChatMessage.user("Say something short")],
                 hooks=LoopHooks(on_token=lambda text: print(text, end="", flush=True)),
                 options=RunOptions(stream=True, prices=gateway.prices.for_target("large")))
    print(f"\n{result.status.value}; charged {gateway.spent_today('large'):.6f} USD")
    for event in events:
        print(f"  {event.model}: {event.outcome}, streamed={event.streamed}, usd={event.usd:.6f}")
