# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""A tiny document model rendered to Markdown and to one self-contained HTML page (no external assets)."""

from __future__ import annotations

import html

CSS = """body{font:15px/1.5 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#1b1f23}
table{border-collapse:collapse;margin:1rem 0;width:100%}th,td{border:1px solid #c8ccd0;padding:4px 8px;
text-align:left;vertical-align:top}th{background:#eef1f4}code,pre{background:#f4f5f7}pre{padding:8px;overflow:auto}
.bad{color:#a40000;font-weight:600}.ok{color:#116611;font-weight:600}"""


def _md_row(cells: list[str]) -> str:
    return "| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in cells) + " |"


class Doc:
    """Blocks: ("h", level, text) / ("p", text) / ("ul", [items]) / ("table", header, rows) / ("pre", text)."""

    def __init__(self, title: str):
        self.title = title
        self.blocks: list[tuple] = []

    def h(self, level: int, text: str) -> None:
        self.blocks.append(("h", level, text))

    def p(self, text: str) -> None:
        self.blocks.append(("p", text))

    def ul(self, items: list[str]) -> None:
        self.blocks.append(("ul", list(items)))

    def table(self, header: list[str], rows: list[list]) -> None:
        self.blocks.append(("table", header, [[str(c) for c in r] for r in rows]))

    def pre(self, text: str) -> None:
        self.blocks.append(("pre", text))

    def markdown(self) -> str:
        out = [f"# {self.title}", ""]
        for b in self.blocks:
            kind = b[0]
            if kind == "h":
                out += [f"{'#' * b[1]} {b[2]}", ""]
            elif kind == "p":
                out += [b[1], ""]
            elif kind == "ul":
                out += [f"- {item}" for item in b[1]] + [""]
            elif kind == "pre":
                out += ["```text", b[1], "```", ""]
            else:
                out += [_md_row(b[1]), "|" + "---|" * len(b[1])]
                out += [_md_row(row) for row in b[2]] + [""]
        return "\n".join(out)

    def html(self) -> str:
        e = html.escape
        out = [f"<!doctype html><html><head><meta charset=utf-8><title>{e(self.title)}</title>",
               f"<style>{CSS}</style></head><body><h1>{e(self.title)}</h1>"]
        for b in self.blocks:
            kind = b[0]
            if kind == "h":
                out.append(f"<h{b[1]}>{e(b[2])}</h{b[1]}>")
            elif kind == "p":
                out.append(f"<p>{e(b[1])}</p>")
            elif kind == "ul":
                out.append("<ul>" + "".join(f"<li>{e(i)}</li>" for i in b[1]) + "</ul>")
            elif kind == "pre":
                out.append(f"<pre>{e(b[1])}</pre>")
            else:
                head = "".join(f"<th>{e(c)}</th>" for c in b[1])
                rows = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in b[2])
                out.append(f"<table><tr>{head}</tr>{rows}</table>")
        out.append("</body></html>")
        return "\n".join(out)
