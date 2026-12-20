# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Ask the guard engine layer what it would say, without Docker and without a network.

``engine_problem(config, available=...)`` forces the "is the engine installed" answer, so the output is the same on
every machine. The real check (``available=None``) looks for the engine on PATH.
"""

import _path  # noqa: F401  (checkout: puts rex_tools and rexlib on sys.path)
from rex_tools import Guard, GuardClient
from rex_tools.guard.engine import engine_name, engine_problem


def main() -> None:
    print("Guard is GuardClient:", Guard is GuardClient)
    print("engine name:", engine_name("C:\\Program Files\\Docker\\docker.exe"))
    for label, config in (("default", {}), ("explicit", {"docker_guard.engine": "podman"})):
        for available in (True, False):
            message, explicit = engine_problem(config, available=available)
            print(f"{label}, installed={available}: problem={message is not None}, explicit={explicit}")
    message, _ = engine_problem({"docker_guard.engine": "podman"}, available=False)
    print(message)


if __name__ == "__main__":
    main()
