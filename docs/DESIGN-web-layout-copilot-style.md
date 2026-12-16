# rex web: layout modelled on the GitHub Copilot agent session page

Status: owner direction 2026-12-16, not built. Reference: the GitHub Copilot "Agents -> Sessions" page (cloud
session view), as seen in the owner's screenshot of 2026-12-16.

## Why
Software developers already know this layout from GitHub. If rex web looks the same, they find their way at once:
"native, familiar". We copy the IDEA of the layout (structure and behaviour), not GitHub's code, logos or exact
styling.

## Layout
- **Left sidebar: Sessions.** Title "Sessions" with a "+" (new session). Sessions grouped by day ("Today",
  "Yesterday", older). Each row: a small status spinner/dot (running / done / failed) and the first line of the
  task, truncated. Current session highlighted. "Collapse sidebar" at the bottom.
- **Top bar of a session:** the task's first line as title, a small cloud/local marker and a dropdown; on the right
  compact icon buttons (notifications, settings) and two text buttons: "Continue in ..." (open the session in the
  terminal / IDE) and "Share".
- **Main column (centred, max width ~ 1000 px):**
  - header line: "<user> started a <local|cloud> session N minutes ago · <model/agent>";
  - the user's prompt as a right-aligned light-grey card;
  - the agent's activity as a quiet timeline on the left: "Thinking" (collapsible), "Subagent: <name>", tool calls,
    each collapsible, with a running timer ("7m 38s");
  - the final answer as normal text below.
- **Bottom: steering box** (fixed, full main width): placeholder "Steer this session. Type / for commands, @ to add
  references."; below it: "+" (attach), a mode dropdown ("Interactive" / autonomous), the model name, a small
  status icon, send button, and a red stop button while running.

## Behaviour
- The user can steer a running session (type into the box while the agent works) and stop it.
- "/" opens commands, "@" adds references (files, other sessions).
- Sessions persist; reopening shows the full timeline.

## Stack (rex rules)
Python stdlib server + plain JS + CSS, no Node, no framework; one CSS file with variables for light/dark.

Sources: owner screenshot of GitHub Copilot cloud session page, 2026-12-16; owner messages 2026-12-16
("otkradni idejata za design-a na rex-web ... taka trjabva da izglezda"; "za da mogat sft dev da se orientirat,
da im e rodno, poznato").

## Addendum 2026-12-16 (second screenshot): mode menu
The mode dropdown in the steering box opens a small menu titled "Mode":
- Interactive - step-by-step collaboration (default, check mark);
- Plan - plan first, execute when ready;
- Autopilot - end-to-end execution without interruption;
and below a separator "Tool permissions: Assisted >" (sub-menu for how tool calls are approved).
Under each answer: thumbs up / thumbs down. rex maps these to its own modes (ask / plan / auto; permission levels).
