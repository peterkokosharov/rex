# Runbook: check the guard copy mode on a real engine (0.5.5)

Executor: a Claude Code session in a rex clone on the fix branch or the tag. Do the steps in order, one command each,
from the repository root, in a POSIX shell (Git Bash on Windows) as a normal user. Change nothing, commit nothing.
`E` below is `docker` or `podman`: run the whole list once for each engine you have. No network and no model are needed.
The script (`tests/live/guard_copy_live.py`) was written without an engine and **has never been run against one**: a
Python traceback may be a fault of the script itself. Report it as it is.

**Read before step 1.**
- Every script step starts like a normal rex, with the real state folder: it removes unmarked `rex-copy-*` volumes whose
  process is gone and prunes old saved copies (older than 7 days or beyond the newest 10). Copy out what you still need
  first. Do not run this while a rex of another system (Windows and WSL) uses the same engine.
- Step 2 replaces the local image `ai-rex-guard:latest`. Step 10 stops the engine, with all other containers on it.
- After steps 9 and 10 the "KEPT" note repeats until the mark file it names is deleted as well.

| # | Command | Expected | If not |
|---|---|---|---|
| 1 | `E version` | client and server versions | the engine is not running (`podman machine start`); report and stop |
| 2 | `E build -t ai-rex-guard:latest .` | ends without an error | report the last 20 lines, stop |
| 3 | `python tests/live/guard_copy_live.py check E` | 2 lines `PASS`, `RESULT: all PASS` | an ImportError: install rex's requirements as in RUNBOOK-linux-test.md step 3; else report the output, stop |
| 4 | `python tests/live/guard_copy_live.py sync E` | 4 lines `PASS` (file/folder swap, broken push, link, big file) | report the whole output, go on |
| 5 | `python tests/live/guard_copy_live.py end E` | 3 lines `PASS` | report the whole output, go on |
| 6 | `python tests/live/guard_copy_live.py kept E` | 5 lines `PASS`; a "KEPT" note before them is normal | report the output and `E volume ls`; remove nothing |
| 7 | `python tests/live/guard_copy_live.py case E` | 2 lines `PASS`. Matters on Windows and macOS | **FAIL blocks the release there**: report the whole output |
| 8 | `E volume ls` | no `rex-copy-...` volume from steps 3 to 7 | report the names |

Needs a person at the keyboard (an agent skips them and says so):

| # | Command | Expected | If not |
|---|---|---|---|
| 9 | `python tests/live/guard_copy_live.py ctrlc E`, press Ctrl+C when asked | `PASS`; `E ps` shows no guard container; then remove the two volumes it names | report `E ps` and `E volume ls` |
| 10 | `python tests/live/guard_copy_live.py gone E`, stop and start the engine when asked | a "KEPT" note, then `PASS`; remove the two volumes it names | report the output |

Podman rootless on Linux: step 6 is the one most likely to fail there (the copy-out command runs as uid 1000).

Report: engine and version, operating system, `git rev-parse --short HEAD`, the step numbers that passed, failed or
were skipped, and the output of every failed step. Delete only the volumes named above and the `rex-live-*` folders in the
temporary directory.
