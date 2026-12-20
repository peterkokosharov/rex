# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Re-record the contract transcripts from today's engine: ``python tests/contract/record.py [name ...]``.

Read README.md first: re-recording changes what the protocol tests pin, so it needs a reason in the commit message.
Records into a scratch home and work folder; a scenario with ``needs`` first replays the transcript it needs.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import contract_wire as wire  # noqa: E402
from contract_scenarios import scenarios  # noqa: E402


def main(names: list[str]) -> int:
    table = scenarios()
    chosen = names or list(table)
    unknown = [n for n in chosen if n not in table]
    if unknown:
        print("unknown scenario:", ", ".join(unknown), "| known:", ", ".join(table), file=sys.stderr)
        return 2
    wire.TRANSCRIPTS.mkdir(exist_ok=True)
    for name in chosen:
        header, steps = table[name]
        with tempfile.TemporaryDirectory() as tmp:
            box = wire.Sandbox(Path(tmp))
            needs = header.get("needs")
            if needs:
                table_header, table_steps = table[needs]
                wire.record(table_header, table_steps, box, Path(tmp) / "needs.jsonl")
            wire.record(header, steps, box, wire.TRANSCRIPTS / f"{name}.jsonl")
        print("recorded", name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
