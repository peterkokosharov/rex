# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.messages`` additions of step S2: ``Usage`` with cache tokens and ``token_usage`` on completions and
chunks. The classes moved from rex are characterised in ``test_messages_characterisation.py``."""

from __future__ import annotations

import dataclasses

import pytest

import rexlib
from rexlib.messages import ChatCompletion, ChatCompletionChunk, Usage


def test_openai_usage_splits_cached_prompt_tokens():
    usage = Usage.from_dict({"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                             "prompt_tokens_details": {"cached_tokens": 30}})
    assert usage == Usage(input_tokens=70, output_tokens=20, cache_read_tokens=30, cache_write_tokens=0)
    assert usage.total_tokens == 120


def test_openai_usage_without_details():
    assert Usage.from_dict({"prompt_tokens": 5, "completion_tokens": 1}) == Usage(5, 1, 0, 0)
    assert Usage.from_dict({"completion_tokens": 3}) == Usage(0, 3, 0, 0)
    assert Usage.from_dict({"prompt_tokens": 5, "prompt_tokens_details": None}) == Usage(5, 0, 0, 0)


def test_anthropic_usage_counts_cache_reads_and_writes_apart():
    usage = Usage.from_dict({"input_tokens": 12, "output_tokens": 7, "cache_read_input_tokens": 1000,
                             "cache_creation_input_tokens": 200})
    assert usage == Usage(input_tokens=12, output_tokens=7, cache_read_tokens=1000, cache_write_tokens=200)
    assert usage.total_tokens == 1219


def test_litellm_usage_moves_cache_writes_out_of_prompt_tokens():
    # LiteLLM (Anthropic behind an OpenAI-shaped answer): prompt_tokens = input + cache reads + cache writes
    usage = Usage.from_dict({"prompt_tokens": 1212, "completion_tokens": 7, "cache_creation_input_tokens": 200,
                             "prompt_tokens_details": {"cached_tokens": 1000}})
    assert usage == Usage(input_tokens=12, output_tokens=7, cache_read_tokens=1000, cache_write_tokens=200)
    assert usage.total_tokens == 1219


def test_responses_usage_does_not_count_cached_input_twice():
    usage = Usage.from_dict({"input_tokens": 1012, "output_tokens": 7, "total_tokens": 1019,
                             "input_tokens_details": {"cached_tokens": 1000}})
    assert usage == Usage(input_tokens=12, output_tokens=7, cache_read_tokens=1000, cache_write_tokens=0)
    assert usage.total_tokens == 1019


@pytest.mark.parametrize("data", [None, [], "x", 3])
def test_no_usage_object(data):
    assert Usage.from_dict(data) is None


def test_bad_numbers_count_as_zero():
    assert Usage.from_dict({"prompt_tokens": "x", "completion_tokens": None,
                            "prompt_tokens_details": {"cached_tokens": -4}}) == Usage()
    assert Usage.from_dict({}) == Usage()
    assert Usage.from_dict({"prompt_tokens": 2, "prompt_tokens_details": {"cached_tokens": 9}}).input_tokens == 0


def test_usage_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        Usage().input_tokens = 1  # type: ignore[misc]


def test_token_usage_on_completion_and_chunk():
    comp = ChatCompletion.from_dict({"id": "c", "model": "m", "created": 0, "choices": [],
                                     "usage": {"prompt_tokens": 4, "completion_tokens": 2}})
    assert comp.token_usage == Usage(4, 2) and comp.usage == {"prompt_tokens": 4, "completion_tokens": 2}
    assert ChatCompletionChunk().token_usage is None
    chunk = ChatCompletionChunk.from_dict({"choices": [], "usage": {"input_tokens": 1, "output_tokens": 1}})
    assert chunk.token_usage == Usage(1, 1)


def test_public_names_resolve_lazily_to_the_module_classes():
    from rexlib import messages

    for name in ("ChatCompletion", "ChatCompletionChunk", "ChatMessage", "ToolCall", "Usage"):
        assert getattr(rexlib, name) is getattr(messages, name)
