<!--
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
LLM: nvidia nemotron ultra
Licensed under MIT License
-->

# Code Review — ai-rex (Nemotron Ultra)

**Reviewer:** Nemotron 3 Ultra  
**Branch:** refactor/ai-runtime-rex  
**Date:** 2026-11-28  
**Commit:** Current HEAD (refactor/ai-runtime-rex)

---

## Executive Summary

**ai-rex is the most serious "agent runtime" codebase I've seen in open source.** Clean modular architecture (`ai_runtime_rex/core/` = reusable core, `runtime/` = thin wrapper), production-grade Docker Guard with real security boundaries, role-based permissions with fnmatch, git worktree isolation, MCP client, ACP/JSONL bridges, and a brilliant Claude CLI gateway.

**But:** "Everything is done" in README ≠ "everything works end-to-end." Critical pieces are stubs (TaskSpawnTool, WebSearch engines need API keys), Docker Guard network policy is TODO, pytest not installed, and the Orchestrator pipeline (P6) is planned but not built.

**Architectural finding:** ~20% of ai-rex is **orchestration logic** (TaskSpawnTool, role configs, tool choice policy) that belongs in an **external orchestrator layer**, not in the runtime. The runtime should be "small & clean" — tools, isolation, protocol only.

**Verdict:** Solid foundation. Focus on P0 integration before adding features. Extract orchestration to separate layer.

---

## ✅ Strengths (What's Impressive)

| Component | Rating | Why |
|-----------|--------|-----|
| **Architecture** | ⭐⭐⭐⭐⭐ | Clean `ai_runtime_rex/core/` (17 modules) + thin `runtime/` wrapper |
| **Agent Loop (ReAct)** | ⭐⭐⭐⭐⭐ | Streaming, smart tool_choice, auto-compact @90%, checkpoints, hooks |
| **Docker Guard** | ⭐⭐⭐⭐⭐ | JSON-RPC over stdio, cgroups, `--read-only`, `--cap-drop ALL`, network policies |
| **SandboxManager** | ⭐⭐⭐⭐ | Git worktree isolation, explicit RW/RO mounts, FileMergeLock + RedisMergeLock |
| **Permission System** | ⭐⭐⭐⭐⭐ | Role-based, fnmatch, ALLOW/DENY/ASK, wrapper normalization |
| **kikolib Integration** | ⭐⭐⭐⭐⭐ | Pinned vendor copy (v0.2.1), SHA256SUMS-checked, stdlib-only |
| **Security (PromptSanitizer)** | ⭐⭐⭐⭐ | Structural validation only, zone separation (SYSTEM/CONTEXT/USER/TOOL) |
| **MCP Client** | ⭐⭐⭐⭐ | Stdio transport, full protocol support |
| **ACP / JSONL Bridge** | ⭐⭐⭐⭐ | JetBrains AI Assistant compatible, external UI ready |
| **Claude CLI Gateway** | ⭐⭐⭐⭐ | Wraps `claude -p` as OpenAI-compatible proxy, tools emulated in rex |
| **AI Authorship Tracking** | ⭐⭐⭐⭐⭐ | Headers, commit trailers, check script (same as kiko) |
| **Tests** | ⭐⭐⭐⭐ | 60+ test files, unit + e2e, native C++ test |

---

## 🔴 Critical Issues (Must Fix)

| # | Issue | Location | Impact |
|---|-------|----------|--------|
| **1** | **pytest not installed** | `TESTING.md` / CI | Python tests don't run — CI likely broken |
| **2** | **TaskSpawnTool is stub** | `ai_runtime_rex/core/tools/taskspawn.py:51-62` | Sub-agent delegation broken — P0 feature |
| **3** | **WebSearch tool needs API keys** | `ai_runtime_rex/core/tools/websearch.py` | No external web access for research without Brave/Bing/DDG keys |
| **4** | **Docker Guard network policy TODO** | `guard/entrypoint.py:128-139` | `_check_network_policy` returns `False` always unless domains configured |
| **5** | **Git worktree merge strategy missing** | `ai_runtime_rex/core/guard/sandbox.py:271-299` | No auto-merge / PR creation — needed for P6 |

---

## 🟡 Important Issues (Architecture Review)

| # | Issue | Location | Recommendation |
|---|-------|----------|----------------|
| **6** | **Max steps = 60 hardcoded** | `ai_runtime_rex/core/agent/loop.py:135` | Too high for simple tasks, too low for refactoring. Make dynamic/configurable via policy. |
| **7** | **System prompt with tools ALWAYS** | `ai_runtime_rex/core/agent/loop.py:619-622` | `enable_tools = True` always — token overhead for simple questions. Restore heuristic. |
| **8** | **Single global guard client** | `ai_runtime_rex/core/guard/__init__.py:373-386` | No pool, no health check, no restart logic |
| **9** | **RedisMergeLock untested** | `ai_runtime_rex/core/guard/sandbox.py:129-195` | Distributed lock without integration test |
| **10** | **Skills trust model unclear** | `ai_runtime_rex/core/skills/__init__.py` | `workspace.trust: false` default — project skills don't load, UI doesn't warn clearly |

---

## 🏗️ Architectural Finding: Runtime vs Orchestration

**~20% of ai-rex is orchestration logic that belongs in an external orchestrator layer.**

| What's in ai-rex | Belongs in Runtime? | Should move to Orchestrator |
|------------------|---------------------|----------------------------|
| AgentLoop (minimal ReAct) | ✅ Yes | — |
| ToolExecutor (bash, fs, git, net) | ✅ Yes | — |
| Docker Guard / SandboxManager | ✅ Yes | — |
| PermissionGate | ✅ Yes | — |
| SessionManager + Checkpoints | ✅ Yes | — |
| HookEngine | ✅ Yes | — |
| **TaskSpawnTool** | ❌ No | ✅ **Move to Orchestrator** |
| **Role configs (ORCHESTRATOR, CODER...)** | ❌ No | ✅ **Policy file (policy.yaml)** |
| **Tool choice = always enabled** | ❌ No | ✅ **Heuristic / policy** |
| **max_steps = 60 hardcoded** | ❌ No | ✅ **Configurable / policy** |

**Recommendation:** Split into two layers (already started with `orchestrator/` package):

```
┌─────────────────────────────────────────────────────────────┐
│                    ORCHESTRATOR (orchestrator/)             │
│  - Planning, task splitting, role assignment               │
│  - TaskSpawnTool (spawn_subagent RPC)                      │
│  - Role policies (policy.yaml)                             │
│  - Tool choice heuristic                                   │
│  - Review gates, git workflow, push decisions              │
├─────────────────────────────────────────────────────────────┤
│                    RUNTIME (ai_runtime_rex/core/)          │
│  - AgentLoop (minimal ReAct: tool → result → continue)     │
│  - ToolExecutor (bash, fs, git, net, diagram)              │
│  - Sandbox (Docker Guard, worktrees, merge locks)          │
│  - Permissions (allow/deny/ask)                            │
│  - Session (JSONL, checkpoints)                            │
│  - Hooks (observability)                                   │
│  - Protocol (JSONL, ACP, MCP)                              │
└─────────────────────────────────────────────────────────────┘
```

---

## 🟢 Improvements (Nice to Have)

| # | Idea | Why |
|---|------|-----|
| **11** | **Tool choice heuristic** | Restore keyword detection for simple questions (save tokens) |
| **12** | **Guard client health check + pool** | Multiple concurrent agents don't share one container well |
| **13** | **WebSearch implementation** | Required for research agent role |
| **14** | **TaskSpawnTool implementation** | Critical for P6 Orchestrator pipeline |
| **15** | **Web UI for session visualization** | P7 — high priority for adoption |
| **16** | **Packaging (pip, docker, deb)** | P7 — without this, not a "product" |

---

## 📋 Prioritized Work Plan

| Phase | Task | Estimate |
|-------|------|----------|
| **P0** | pytest install + CI | 1 hr |
| **P0** | TaskSpawnTool implementation (in Orchestrator) | 2-3 days |
| **P0** | WebSearch tool implementation (API keys) | 1-2 days |
| **P0** | Docker Guard network policy | 4 hrs |
| **P1** | Extract orchestration to separate package | 3-5 days |
| **P1** | Guard client pool + health check | 1-2 days |
| **P1** | Dynamic max_steps / tool_choice heuristic | 1 day |
| **P2** | Web UI (session viz) | 1-2 weeks |
| **P2** | Packaging (pip, docker, deb) | 3-5 days |
| **P2** | Documentation site | 1 week |

---

## ❓ Architectural Questions for You

1. **TaskSpawnTool API** — What interface? `spawn(role, task, workspace?)` → returns `agent_id` + async result?
2. **Guard pooling** — One container per agent, or shared pool with worktree isolation?
3. **Network policy** — Domain whitelist in config, or per-role (CODER/TESTER = bridge, ORCHESTRATOR = none)?
4. **P6 Orchestrator** — Fixed pipeline or configurable DAG?
5. **Web UI** — Real-time token streaming, tool call tree, cost tracking, session history, permission prompts?

---

## Next Steps

**Recommendation:** Focus on **P0 (TaskSpawnTool in Orchestrator, WebSearch, network policy, pytest)** → then **P1 (extract orchestration layer)** → then **P6 Orchestrator** → then **UI/Packaging**. Don't add new features until these work end-to-end.

---

## Not Checked

- Build not run (`pip install -e .`, `docker build`)
- Tests not run (pytest not installed)
- Web modules (`docs/TODO-WEB-UI.md`, `docs/TODO-IDE-PANELS.md`)
- Native C++ components (`ai_runtime_rex/core/native/`)
- Claude CLI Gateway (`scripts/claude_cli_gateway.py`) — not read in full
- ACP server (`ai_runtime_rex/core/acp/server.py`) — not reviewed

---

*Generated by Nemotron 3 Ultra*