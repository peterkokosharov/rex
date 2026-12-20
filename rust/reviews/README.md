<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com> -->
<!-- AI models: claude-opus-5-5 -->

# reviews

Reviewer (Opus) verdicts per step: `RNN-ACCEPT.md` / `RNN-REJECT.md`, and deep-review reports. Written by the
reviewer only, in "KIT:" commits (a kit path: the implementer never writes here). Every ACCEPT cites the CI run
of `.github/workflows/rex-kernel-gates.yml` (URL + commit sha; every run successful: for the `RNN: tests` commit
that means the trusted gate was RED, for the `RNN: code` commit GREEN), the pinned kiko commit of `rust/KERNEL.pin`, and the output line of
`check_kit.py --reviewer KIT_BASE`. A REJECT lists findings with ids (`F1`, `F2`, ...): each
`RNN: review fix` commit must name one of them. Logs under
`rust/run/` are never cited as evidence.
