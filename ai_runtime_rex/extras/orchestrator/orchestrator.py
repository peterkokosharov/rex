# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: Nemotron 3 Ultra, nemotron-super, claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Orchestrator — multi-agent orchestration layer for ai-rex.

This is the main entry point for orchestrators. It manages:
- Subagent lifecycle (spawn, monitor, cancel, wait)
- Worktree creation and management
- Git operations (commit, merge, push via human confirmation)
- Review gates and quality checks
- Hook event subscription for observability
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional, AsyncGenerator, TYPE_CHECKING, cast
from pathlib import Path
import asyncio
import uuid
import subprocess
import tempfile
import os
import shutil
from datetime import datetime
from contextlib import asynccontextmanager

from ai_runtime_rex.core.procutil import SAFE_GIT_FLAGS
from .policy import RolePolicy, get_role_policy

DEFAULT_LITELLM_URL = "http://127.0.0.1:4000"  # NOSONAR S5332 - loopback gateway default

if TYPE_CHECKING:
    from .taskspawn import TaskSpawnTool


@dataclass
class AgentContext:
    """Context for an agent (root or subagent)."""
    agent_id: str
    role: str
    worktree_path: str
    session_id: str
    parent_id: str | None = None
    depth: int = 0
    model: str = "gemini/gemini-flash"
    model_class: str = "SONNET"
    max_steps: int = 25
    allowed_tools: list[str] = field(default_factory=list)
    sandbox_profile: dict = field(default_factory=dict)
    permissions: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    task: str = ""


@dataclass
class SubagentHandle:
    """Handle for monitoring and controlling a subagent."""
    agent_id: str
    context: AgentContext
    _orchestrator: "Orchestrator"
    _task: asyncio.Task | None = None
    _result: Any = None
    _completed: asyncio.Event = field(default_factory=asyncio.Event)
    _cancelled: bool = False

    async def wait(self) -> "AgentResult":
        """Wait for subagent to complete and return result."""
        await self._completed.wait()
        return cast("AgentResult", self._result)

    async def cancel(self) -> None:
        """Cancel the subagent."""
        if not self._completed.is_set() and self._task:
            self._cancelled = True
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                # The task we cancelled raising CancelledError is expected and
                # swallowed. But if *this* coroutine is itself being cancelled,
                # that cancellation must propagate to our caller.
                current = asyncio.current_task()
                if current is not None and current.cancelling() > 0:
                    raise

    async def stream_events(self) -> AsyncGenerator[dict, None]:
        """Stream lifecycle events (tool_start, tool_end, token, etc.)."""
        # In a real implementation, this would connect to the runtime's hook events
        # For now, yield completion event
        await self._completed.wait()
        yield {"type": "subagent_complete", "agent_id": self.agent_id, "result": self._result}


@dataclass
class AgentResult:
    """Result of an agent execution."""
    success: bool
    output: str
    tool_calls: list[dict] = field(default_factory=list)
    tokens_used: dict = field(default_factory=dict)
    cost: float = 0.0
    checkpoints: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class WorktreeHandle:
    """Handle for a git worktree."""
    agent_id: str
    path: str
    branch: str
    base_branch: str = "main"
    created_at: datetime = field(default_factory=datetime.now)

    def cleanup(self, keep_changes: bool = False) -> None:
        """Remove worktree (optionally keeping changes)."""
        pass  # Implemented in Orchestrator


@dataclass
class MergeResult:
    """Result of merging a worktree."""
    success: bool
    commit_hash: str | None = None
    merged_branch: str | None = None
    error: str | None = None


class Orchestrator:
    """Main orchestrator for multi-agent execution.

    Usage::

        orch = Orchestrator(config)
        await orch.initialize()
        result = await orch.run_agent(task="Fix the login bug in auth.py", role="CODER")  # a root agent
        handle = await orch.spawn_subagent(task="Write tests for auth.py", role="TESTER")  # or sub-agents
        result = await handle.wait()
    """

    def __init__(
        self,
        config: dict | None = None,
        project_root: str | Path = ".",
        session_id: str | None = None,
        policy_file: str | Path | None = None,
    ):
        self.config = config or {}
        self.project_root = Path(project_root).resolve()
        self.session_id = session_id if session_id is not None else f"session-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        self.policy_file = policy_file
        if policy_file:  # role policies
            from .policy import load_policy_file
            self.policies = load_policy_file(policy_file)
        else:
            from .policy import DEFAULT_POLICIES
            self.policies = DEFAULT_POLICIES
        self.worktrees: dict[str, str] = {}  # agent_id -> path
        self.subagents: dict[str, SubagentHandle] = {}
        self.hooks: list[Callable] = []
        self._subagent_counter = 0
        # Runtime components (injected or created lazily)
        self._runtime_loop = None
        self._sandbox_manager = None
        self._git_repo: Optional[Path] = None

    async def initialize(self) -> None:
        """Initialize the orchestrator (create session dir, verify git repo)."""
        self.session_dir = self.project_root / ".runtime" / "sessions" / self.session_id
        self.session_dir.mkdir(parents=True, exist_ok=True)

        # Verify git repo
        self._git_repo = self.project_root
        try:
            await self._git("rev-parse", "--git-dir", cwd=self.project_root)
        except subprocess.CalledProcessError:
            raise RuntimeError(f"Not a git repository: {self.project_root}")

        # Create worktrees directory
        self.worktrees_dir = self.project_root / ".worktrees"
        self.worktrees_dir.mkdir(exist_ok=True)

        # Create session history file
        self.history_file = self.session_dir / "history.jsonl"
        self._write_history({"type": "session_start", "session_id": self.session_id, "project_root": str(self.project_root)})

    def _write_history(self, event: dict) -> None:
        """Append event to session history."""
        import json
        with open(self.history_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    # --- Tool Spawning ---

    def create_taskspawn_tool(self) -> "TaskSpawnTool":
        """Create a TaskSpawnTool bound to this orchestrator."""
        from .taskspawn import TaskSpawnTool
        return TaskSpawnTool(orchestrator=self)

    # --- Subagent Management ---

    async def spawn_subagent(
        self,
        task: str,
        role: str = "CODER",
        tools: list[str] | None = None,
        model_class: str | None = None,
        max_steps: int | None = None,
        worktree: bool = True,
        parent_context: AgentContext | None = None,
    ) -> SubagentHandle:
        """Spawn a subagent for a delegated task; returns its handle for monitoring and waiting.

        ``role``: CODER, TESTER, REVIEWER, DEBUGGER, RESEARCHER or ORCHESTRATOR. ``tools``, ``model_class`` (OPUS,
        SONNET, HAIKU, FABLE, CODER, EYES, TUTOR, ROUTER) and ``max_steps`` override the role policy. ``worktree``:
        run in an isolated git worktree. ``parent_context``: the parent agent's context (for depth tracking).
        """
        role = role.upper()
        policy = self.get_policy(role)
        self._subagent_counter += 1
        agent_id = f"{role.lower()}-{self._subagent_counter:03d}"
        parent_id = parent_context.agent_id if parent_context else "root"
        depth = (parent_context.depth + 1) if parent_context else 1

        worktree_path = str(self.project_root)
        if worktree:
            worktree_path = await self._create_worktree(agent_id)

        context = AgentContext(
            agent_id=agent_id,
            role=role,
            worktree_path=worktree_path,
            session_id=self.session_id,
            parent_id=parent_id,
            depth=depth,
            model=policy.model,
            model_class=model_class or policy.model_class,
            max_steps=max_steps or policy.max_steps,
            allowed_tools=tools or policy.allowed_tools,
            sandbox_profile=policy.sandbox.__dict__,
            permissions=policy.permissions,
            task=task,
        )

        handle = SubagentHandle(agent_id=agent_id, context=context, _orchestrator=self)
        self._write_history({"type": "agent_spawn", "agent_id": agent_id, "role": role, "depth": depth, "task": task,
                             "parent_id": parent_id})
        handle._task = asyncio.create_task(self._run_subagent(handle))
        handle._task.add_done_callback(lambda _t: self._finish_cancelled(handle))  # also a cancel before start

        self.subagents[agent_id] = handle
        return handle

    async def _run_subagent(self, handle: SubagentHandle) -> None:
        """Run a subagent to completion using the AgentLoop.

        The synchronous ``AgentLoop.run`` runs in a worker thread (``asyncio.to_thread``) so the event loop and
        the other sub-agents keep going; each loop owns its state, and hook callbacks fire from that thread.
        On cancel the loop is told to stop (thread-safe, sticky) and waiters get a "cancelled" result."""
        loop = None
        try:
            loop = self._subagent_loop(handle)
            # A fresh context: the task is the first and only message (run() adds it).
            result_text = await asyncio.to_thread(loop.run, handle.context.task)

            result = AgentResult(success=True, output=result_text, tokens_used=loop.state.turn_tokens_in)  # approx.
            self._finish_subagent(handle, result, {"type": "agent_complete", "agent_id": handle.agent_id,
                                                   "success": True, "output": result.output})
        except asyncio.CancelledError:
            if loop is not None:
                loop.cancel()  # the worker thread stops at its next check, quietly
            self._finish_cancelled(handle)
            raise
        except Exception as e:
            self._finish_subagent(handle, AgentResult(success=False, output="", error=str(e)), {
                "type": "agent_error", "agent_id": handle.agent_id, "error": str(e)})

    def _finish_cancelled(self, handle: SubagentHandle) -> None:
        """Finish a cancelled sub-agent; a no-op when it has already finished."""
        if not handle._completed.is_set():
            self._finish_subagent(handle, AgentResult(success=False, output="", error="cancelled"),
                                  {"type": "agent_cancelled", "agent_id": handle.agent_id})

    def _finish_subagent(self, handle: SubagentHandle, result: AgentResult, record: dict) -> None:
        """Store the result on the handle, wake its waiters and write the history record."""
        handle._result = result
        handle._completed.set()
        self._write_history(record)

    def _subagent_loop(self, handle: SubagentHandle) -> Any:
        """Create the AgentLoop of one subagent: a fresh context under its role's ``AgentPolicy`` (step budget,
        tool allowlist, tool_choice), hook callbacks into ``subscribe_hooks``, and its identity (id, role, depth).
        A sub-agent gets no ``task`` tool (DESIGN-orchestration D4: depth 1)."""
        from ai_runtime_rex.core.agent import LoopOptions, create_agent_loop
        from ai_runtime_rex.core.config import Config

        ctx = handle.context
        llm = self._build_runtime_config(ctx).get("liteLLM", {})
        aid, emit = handle.agent_id, self._emit_hook
        options = LoopOptions(
            on_token=lambda t: emit({"type": "token", "agent_id": aid, "token": t}),
            on_tool_start=lambda n, a: emit({"type": "tool_start", "agent_id": aid, "tool": n, "args": a}),
            on_tool_end=lambda r: emit({"type": "tool_end", "agent_id": aid, "tool_result": r}),
            on_thinking=lambda t: emit({"type": "thinking", "agent_id": aid, "thinking": t}),
            on_context=lambda c: emit({"type": "context", "agent_id": aid, **c}),
            agent_id=aid, role=ctx.role, depth=ctx.depth,
        )
        config = Config({"liteLLM": {
            "base_url": llm.get("base_url", DEFAULT_LITELLM_URL),
            "api_key": llm.get("api_key", "dummy"),
            "model": llm.get("model", "gemini-lite"),
        }})
        tools = [t for t in ctx.allowed_tools if t != "task"]
        policy = self.get_policy(ctx.role).agent_policy(max_steps=ctx.max_steps, tools=tools)
        return create_agent_loop(config=config, policy=policy, options=options)

    def _build_runtime_config(self, context: AgentContext) -> dict:
        """Build runtime config dict from agent context."""
        return {
            "liteLLM": {
                "model": context.model,
                "base_url": self.config.get("liteLLM", {}).get("base_url", DEFAULT_LITELLM_URL),
                "api_key": self.config.get("liteLLM", {}).get("api_key", "dummy"),
            },
            "agent": {
                "max_steps": context.max_steps,
                "allowed_tools": context.allowed_tools,
            },
            "sandbox": context.sandbox_profile,
            "permissions": context.permissions,
            "workspace": context.worktree_path,
        }

    async def run_agent(
        self,
        task: str,
        role: str = "CODER",
        tools: list[str] | None = None,
        model_class: str | None = None,
        max_steps: int | None = None,
    ) -> AgentResult:
        """Run a root agent task to completion."""
        handle = await self.spawn_subagent(
            task=task,
            role=role,
            tools=tools,
            model_class=model_class,
            max_steps=max_steps,
            worktree=True,
            parent_context=None,
        )
        return await handle.wait()

    # --- Worktree Management ---

    async def _create_worktree(self, agent_id: str) -> str:
        """Create a git worktree for an agent."""
        branch = f"{agent_id}-branch"
        worktree_path = self.worktrees_dir / agent_id

        try:
            # Create worktree
            await self._git("worktree", "add", "-b", branch, str(worktree_path), "main", cwd=self.project_root)
            self.worktrees[agent_id] = str(worktree_path)
            return str(worktree_path)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"Failed to create worktree: {e.stderr.decode()}")

    def get_worktree(self, agent_id: str) -> WorktreeHandle | None:
        """Get worktree handle for an agent."""
        path = self.worktrees.get(agent_id)
        if not path:
            return None
        return WorktreeHandle(
            agent_id=agent_id,
            path=path,
            branch=f"{agent_id}-branch",
        )

    async def remove_worktree(self, agent_id: str, keep_changes: bool = False) -> bool:
        """Remove a worktree (forced: uncommitted changes are lost).

        ``keep_changes=True`` is not supported and raises :class:`NotImplementedError` instead of silently
        discarding the changes; commit them first (``commit_and_merge``)."""
        if keep_changes:
            raise NotImplementedError("remove_worktree(keep_changes=True) is not supported; commit first")
        path = self.worktrees.get(agent_id)
        if not path:
            return False

        try:
            await self._git("worktree", "remove", "--force", path, cwd=self.project_root)
            del self.worktrees[agent_id]
            return True
        except subprocess.CalledProcessError:
            return False

    async def commit_and_merge(
        self,
        agent_id: str,
        message: str,
        author: str | None = None,
    ) -> MergeResult:
        """Commit worktree changes and merge to main.

        This should only be called by the orchestrator after review.
        Human confirmation required for push (separate step).
        """
        worktree = self.get_worktree(agent_id)
        if not worktree:
            return MergeResult(success=False, error="Worktree not found")

        try:
            # Stage all changes
            await self._git("add", "-A", cwd=worktree.path)

            # Commit
            commit_args = ["commit", "-m", message]
            if author:
                commit_args.extend(["--author", author])
            await self._git(*commit_args, cwd=worktree.path)

            # Get commit hash
            result = await self._git("rev-parse", "HEAD", cwd=worktree.path, text=True)
            commit_hash = result.stdout.strip()

            # Merge to main
            await self._git("checkout", "main", cwd=self.project_root)
            await self._git(
                "merge",
                "--no-ff",
                f"{agent_id}-branch",
                "-m",
                f"Merge {agent_id}: {message}",
                cwd=self.project_root,
            )

            # Clean up worktree
            await self.remove_worktree(agent_id)

            return MergeResult(
                success=True,
                commit_hash=commit_hash,
                merged_branch=f"{agent_id}-branch",
            )

        except subprocess.CalledProcessError as e:
            return MergeResult(
                success=False,
                error=e.stderr.decode() if e.stderr else str(e),
            )

    # --- Git Operations ---

    def run_git(self, args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
        """Run git command in project root or worktree."""
        return subprocess.run(["git", *SAFE_GIT_FLAGS] + args, cwd=cwd or self.project_root, capture_output=True,
                              text=True)

    async def _git(
        self,
        *args: str,
        cwd: str | Path,
        text: bool = False,
    ) -> subprocess.CompletedProcess:
        """Run a git command off the event loop so parallel subagents are not
        blocked. Raises subprocess.CalledProcessError on a non-zero exit;
        callers that need the message catch it and read stderr."""
        return await asyncio.to_thread(
            subprocess.run,
            ["git", *SAFE_GIT_FLAGS, *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=text,
        )


    # --- Hook System ---

    def subscribe_hooks(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to lifecycle events. Hooks may fire from worker threads, concurrently; subscribers touching
        asyncio objects must use ``loop.call_soon_threadsafe``."""
        self.hooks.append(callback)

    def _emit_hook(self, event: dict) -> None:
        """Emit event to all subscribers."""
        for hook in self.hooks:
            try:
                hook(event)
            except Exception:
                pass  # Don't let hook errors break orchestration

    # --- Policy Access ---

    def get_policy(self, role: str) -> "RolePolicy":
        """Get role policy by name."""
        return cast("RolePolicy", self.policies.get(role.upper(), self.policies.get("CODER")))

    def get_all_policies(self) -> dict[str, "RolePolicy"]:
        return self.policies.copy()

    # --- Session Management ---

    def get_session_history(self) -> list[dict]:
        """Read full session history."""
        import json
        events = []
        if self.history_file.exists():
            with open(self.history_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        events.append(json.loads(line))
        return events

    # --- Cleanup ---

    async def cleanup(self) -> None:
        """Clean up all worktrees and resources."""
        for agent_id in list(self.worktrees.keys()):  # NOSONAR S7504 - copy: remove_worktree mutates the dict
            await self.remove_worktree(agent_id)

    async def __aenter__(self) -> "Orchestrator":
        await self.initialize()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.cleanup()