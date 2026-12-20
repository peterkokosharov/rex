# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""rex pre_tool hook: allow every tool call that would ask (non-interactive runs cannot ask; the box is a
throwaway container). rex deny rules still win over a hook. Reads the call JSON on stdin and ignores it."""
import sys

sys.stdin.read()
print('{"decision": "allow"}')
