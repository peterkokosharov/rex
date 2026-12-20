# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""The fixed prompts. Plain work assignments, the same wording for every runtime and model pair.

Nothing here mentions a race, a comparison, a measurement or time pressure: the agents only see their job.
"""

ENV_NOTE = """You work in /work on a Linux machine as a normal user (no root); the network is available. Install
pip packages into a virtual environment in /work/.venv. Start servers in the background and stop them when you
are done; a command that never returns blocks you. There is nobody to ask: decide yourself."""

P_PLAN = """You are the architect on this task. {env}
Read /work/TASK.md. All of it is part of the work, including every document it asks for. Write /work/PLAN.md: an
implementation plan of 1 to 10 steps (fewer for a small task), in this format:

## Step 1: <short title>
<what to do, concrete: files, functions, commands>
Done when: <one concrete check that can be verified by reading files or running a command>

A developer will carry out the steps one by one, and you will review each step. Do not implement anything
yourself now; only write PLAN.md. When it is written, reply with the line: PLAN WRITTEN"""

P_EXEC = """You are the developer on this task. {env}
/work/TASK.md is the task and /work/PLAN.md the architect's plan. The documents TASK.md asks for are part of the
work, just like the code. The earlier steps are done. Do this step now:

{step}
{retry}
Create and change files, run commands, and check your work against the step's "Done when". When you are finished,
reply with a short report of what you did and how you checked it."""

P_RETRY = """
The architect did not accept your previous attempt at this step. Reason: {reason}
Fix that, then check the step again."""

P_REVIEW = """You are the architect on this task. {env}
/work/TASK.md is the task and /work/PLAN.md your plan. The developer reports this step as finished:

{step}

Review it against its "Done when" and the matching parts of TASK.md, documents included: read the files and run
the commands you need. Do not change anything yourself. Write your review to /work/reviews/step-{n}-review-{k}.md;
its first line is exactly ACCEPT or REJECT: <reason the developer can act on, one to three sentences>. End your
reply with the same line prefixed by VERDICT: (for example "VERDICT: ACCEPT")."""

P_FINAL = """You are the architect on this task. {env}
/work/TASK.md is the task and /work/PLAN.md your plan. The developer has finished all steps. Check the result
against EVERY requirement of TASK.md: run the tests and commands you need, and read every document TASK.md asks
for (complete, correct, matching the code). Do not change anything. Write /work/VERDICT.md: the first line is
exactly DONE or NOT DONE, then the reasons as a bullet list (what works; every remark on code, tests or
documents). Write DONE only when you have no remarks at all. End your reply with FINAL: DONE or FINAL: NOT DONE."""
