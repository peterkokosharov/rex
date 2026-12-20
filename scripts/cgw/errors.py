# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""Gateway errors: GatewayError becomes an OpenAI-style error response, ProtocolError is a bad model reply."""

from __future__ import annotations

from typing import Any

INVALID_REQUEST = "invalid_request_error"  # the OpenAI error type of a client mistake


class GatewayError(Exception):
    """Error that maps to an OpenAI-style error response."""

    def __init__(self, status: int, message: str, err_type: str = "gateway_error", log_detail: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.err_type = err_type
        self.log_detail = log_detail  # short "why" for the log line (exit code, CLI reason, protocol reason)


class ProtocolError(Exception):
    """The model's reply broke the tool protocol. The message is short and safe to log or echo."""


def bad_request(message: str) -> GatewayError:
    return GatewayError(400, message, INVALID_REQUEST)


def one_line(text: Any, limit: int = 160) -> str:
    """First non-empty line of a text, clipped, for error messages and the log."""
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()[:limit]
    return ""
