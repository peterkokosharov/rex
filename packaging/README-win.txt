ai-rex notes

- ai-rex REQUIRES Git for Windows (Git Bash, https://git-scm.com/download/win): with --local-tools it runs every
  bash command with Git Bash, never cmd.exe.
- The program folder is called `rex` (front-ends such as the C++ TUI and the Qt GUI look for that name); the command is
  rex\ai-rex.cmd. Try:  ai-rex.cmd --help
- The C++ TUI users: the installed folder %USERPROFILE%\apps\ai-rex contains `rex`; unzip-only use works too (payload\rex).
- rex\ is a portable install (it holds .ai-rex-install): ai-rex reads rex\rex.config (copy rex.config.example)
  and keeps its state (history, sessions, allow buffer, saved permission rules) in rex\state. Older zips used
  %USERPROFILE%\.config\ai-rex instead; that folder is no longer read for state. AI_REX_STATE_DIR overrides.
- rex_native.dll is optional; if it is missing or cannot be loaded, the pure Python fallback is used.
- Endpoint and key are normally passed by the front-end as AI_REX_LITELLM__BASE_URL and AI_REX_LITELLM__API_KEY.
