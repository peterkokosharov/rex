# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""A tiny MCP server over stdio for the examples and tests (standard library only, no network).

Tools: ``echo`` (returns its text), ``add`` (a + b), ``fail`` (answers with ``isError``).
It reads one JSON-RPC message per line from stdin and writes one per line to stdout.
"""

import json
import sys

TOOLS = [
    {"name": "echo", "description": "Return the text unchanged",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "add", "description": "Add two numbers",
     "inputSchema": {"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}}},
    {"name": "fail", "description": "Always reports a tool error", "inputSchema": {"type": "object"}},
]


def call(name, args):
    if name == "echo":
        return {"content": [{"type": "text", "text": str(args.get("text", ""))}]}
    if name == "add":
        return {"content": [{"type": "text", "text": str(args.get("a", 0) + args.get("b", 0))}]}
    return {"content": [{"type": "text", "text": "this tool always fails"}], "isError": True}


def answer(msg):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                "serverInfo": {"name": "echo-server", "version": "1"}}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        return call(params.get("name"), params.get("arguments") or {})
    return None


def main():
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:  # a notification such as notifications/initialized: no answer
            continue
        result = answer(msg)
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        reply.update({"result": result} if result is not None else {"error": {"code": -32601, "message": "unknown method"}})
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
