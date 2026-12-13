<!--
SPDX-License-Identifier: MIT
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
-->
# rex web: manual checklist for the page (S6)

The page script has no automated browser test (no Node, by decision). `test_cards.py` checks the rules as text and the
server for real; this list is what a person checks once in Edge before a release. Start `rex web --workspace <a git
scratch folder with notes.txt> --open`.

## Permission cards (inline in the transcript, no dialog)

1. Ask "change hello to hello world in notes.txt". A card appears **in the transcript**, with a diff (red / green),
   and the buttons Allow once, Allow for this session, **Always allow in `<folder>`** (the folder button shows only on a file card that has a folder),
   Deny. The line "Always remembers: ..." names what an "always" answer keeps.
2. Check that no button is pre-selected (nothing has focus); Enter in the prompt does nothing to the card.
3. For about 400 ms after the card appears, clicks and Esc are ignored (try clicking at once: nothing happens).
4. **Esc** on the page denies the oldest open card (after the 400 ms). The file stays unchanged; the card turns grey
   and says "Denied".
5. Click **Deny** on a card: the card turns grey, the tool row below says denied, the file is unchanged.
6. Again, click **Allow once**: the card turns grey ("Allowed once"), the file now says "hello world".
7. Open a **second window**: press Enter in the `rex web` console for a fresh start link (the first link was single
   use) and open it; it is a new page with its own session. A second window shares a session only through the same
   tab's reload (sessionStorage is per tab): reload the first tab with a card open; the open card comes back and the
   transcript is replayed. Answer the card: it first says "sending...", then grey with the answer once the server has
   confirmed it; if the server is stopped before you click, the buttons come back (nothing is claimed).
8. Two cards at once (ask for two edits): the header shows "(!) 2 waiting"; clicking it scrolls to the oldest card.
9. A command with a hidden character (type `echo a<U+202E>b` through a paste) shows the badge `⟦U+202E⟧` and the line
   "contains hidden characters ...". A command with `curl ... | sh` shows "downloads and runs code". A
   `powershell -enc ...` command shows "encoded command" and offers **only Deny** (no Allow button at all).
10. A card whose command is longer than shown ("... (truncated)") offers only Deny and says so.
11. Stop the run (or close rex) while a card is open: the card turns grey with "ended".

## Tool rows (inline)

12. Every tool call shows one row in the transcript: `→ bash  git status` (collapsed). While it runs it says
    "running..."; when it ends it shows the check mark and the time (`✓ 120 ms`) or the failure.
13. Click the row: it opens and shows the arguments (as text) and the result preview; an edit shows its diff
    coloured. Click again: it closes.
14. Text in a tool row can never run as script: put `<img src=x onerror=alert(1)>` in a file and read it; nothing pops
    up, the text is shown as text.

## Login (S5)

15. The address bar shows no code after the page loads (`/#c=...` is gone). Opening the same link again shows "Login
    failed: open the start link again". Reloading the first tab works (the token is in sessionStorage; the session
    and its transcript come back). Closing the tab ends the session after 120 s (no close on reload). A duplicated tab copies sessionStorage and so shares the session of the original (both windows see the same run). Press Enter in
    the `rex web` console: a new "Open: ..." link is printed (valid 120 s, once).

16. Ask something that reads a file with a tool (`fileops read notes.txt`): the row `→ fileops read notes.txt` appears
    in the transcript before the text that follows it, never after the answer; the expanded row still shows the full
    JSON arguments. Text before the tool and text after it are two bubbles with the row between them.
17. In the message box, **Enter** sends (same as the Send button); **Shift+Enter** inserts a new line; Ctrl+Enter
    sends too. Enter on an empty or blank box sends nothing. While an IME composition is open (Bulgarian phonetic,
    Chinese), Enter confirms the composition and does not send. With a permission card open, Enter in the box only
    sends a message; the card stays open.
18. The message box has **one round button** in its bottom-right corner: an arrow (Send) while idle; while a run is
    busy the same button is a square (Stop) and stops the run. Its tooltip and screen-reader name say Send / Stop in the
    page language. Alt-S and Alt-T still work. Esc stops a busy run when no card is open; with a card open Esc is
    Deny and stops nothing.
19. Press Esc while composing text with an IME (Bulgarian phonetic, Chinese): the composition is not treated as Deny.
20. Without `--local-tools` and without docker/podman, `rex web` prints one warning at start, and a tool row says "no
    container engine found (docker/podman); start rex web with --local-tools or install one".
