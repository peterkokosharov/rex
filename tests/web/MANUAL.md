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
   and the buttons Allow once, Allow for this session, **Always for `<folder>`** (the folder button shows only on a file card that has a folder),
   Deny. The line "Always remembers: ..." names what an "always" answer keeps.
2. Check that no button is pre-selected (nothing has focus); Enter in the prompt does nothing to the card.
3. For about 400 ms after the card appears, clicks and Esc are ignored (try clicking at once: nothing happens).
4. **Esc** on the page denies the oldest open card (after the 400 ms). The file stays unchanged; the card turns grey
   and says "Denied".
5. Click **Deny** on a card: the card turns grey, the tool row below says denied, the file is unchanged.
6. Again, click **Allow once**: the card turns grey ("Allowed once"), the file now says "hello world".
7. Open the page in a **second window** (the start link was single use: reload the first tab, or use the cookie
   login) and ask a question that needs a card. Both windows show the card; answer in one: the **second window**
   greys the same card ("answered in another window") within a second.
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
    failed: open the start link again". Reloading the first tab works (cookie).
