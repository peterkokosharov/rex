# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: Nemotron 3 Ultra, claude-opus-5-5
# Licensed under MIT License

"""Tests for the orchestrator layer: role policies, the ``task`` tool, Orchestrator spawn/worktree/merge, handles.

Un-parked in cleanup step 13 (the orchestrator is the layer that owns delegation now). Real git in a temporary
repository; the sub-agent run itself (``_run_subagent``) is replaced by a fake, so no model is ever called.
"""

from __future__ import annotations

import asyncio
import functools
import tempfile
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from ai_runtime_rex.extras.orchestrator import Orchestrator, AgentContext, SubagentHandle
from ai_runtime_rex.extras.orchestrator.orchestrator import AgentResult
from ai_runtime_rex.extras.orchestrator.policy import get_role_policy, DEFAULT_POLICIES, load_policy_file
from ai_runtime_rex.extras.orchestrator.taskspawn import TaskSpawnTool


@pytest.fixture
def temp_dir():
    temp = tempfile.mkdtemp()
    yield Path(temp)
    shutil.rmtree(temp, ignore_errors=True)


async def _fake_run(handle):
    """Stand-in for Orchestrator._run_subagent: finish at once, no model call."""
    handle._result = AgentResult(success=True, output="fake")
    handle._completed.set()


def async_test(fn):
    """Run an ``async def`` test body with ``asyncio.run`` (no pytest-asyncio); initialise and clean up an
    ``orchestrator`` fixture inside the same event loop."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        async def runner():
            orch = kwargs.get("orchestrator")
            try:
                if orch is not None:
                    await orch.initialize()
                return await fn(*args, **kwargs)
            finally:
                if orch is not None:
                    await orch.cleanup()

        return asyncio.run(runner())

    return wrapper


class TestRolePolicy:
    """Test role policies."""

    def test_default_policies_exist(self):
        """All default roles should have policies."""
        expected_roles = {"ORCHESTRATOR", "CODER", "TESTER", "REVIEWER", "DEBUGGER", "RESEARCHER"}
        assert set(DEFAULT_POLICIES.keys()) == expected_roles

    def test_coder_policy(self):
        """CODER policy should have correct defaults."""
        policy = get_role_policy("CODER")
        assert policy.name == "CODER"
        assert policy.model_class == "SONNET"
        assert policy.max_steps == 25
        assert "fileops" in policy.allowed_tools
        assert "bash" in policy.allowed_tools
        assert "git" in policy.allowed_tools
        assert policy.sandbox.network == "bridge"

    def test_tester_policy(self):
        """TESTER policy should deny write operations."""
        policy = get_role_policy("TESTER")
        assert policy.name == "TESTER"
        assert policy.model_class == "HAIKU"
        assert "fileops:write" in policy.permissions.get("deny", [])
        assert "git:push" in policy.permissions.get("deny", [])

    def test_reviewer_policy(self):
        """REVIEWER policy should be read-only."""
        policy = get_role_policy("REVIEWER")
        assert policy.name == "REVIEWER"
        assert policy.model_class == "OPUS"
        assert "fileops:write" in policy.permissions.get("deny", [])
        assert "bash:*" in policy.permissions.get("deny", [])

    def test_fallback_to_coder(self):
        """Unknown role should fall back to CODER."""
        policy = get_role_policy("UNKNOWN_ROLE")
        assert policy.name == "CODER"


class TestTaskSpawnTool:
    """Test TaskSpawnTool functionality."""

    @pytest.fixture
    def mock_orchestrator(self):
        """Create a mock orchestrator."""
        orch = Mock()
        orch.get_policy.return_value = Mock(
            model_class="SONNET",
            allowed_tools=["fileops", "bash", "git"],
            max_steps=25,
        )
        return orch

    @pytest.fixture
    def tool(self, mock_orchestrator):
        """Create TaskSpawnTool with mock orchestrator."""
        return TaskSpawnTool(orchestrator=mock_orchestrator)

    def test_schema(self, tool):
        """Tool should have correct schema."""
        schema = tool.schema
        assert schema.name == "task"
        props = schema.parameters["properties"]
        assert {"prompt", "role", "tools", "model_class", "max_steps", "worktree"} <= set(props)
        assert schema.parameters["required"] == ["prompt"]

    def test_execute_missing_prompt(self, tool):
        """Execute should fail without prompt."""
        result = tool.execute()
        assert result.success is False
        assert "prompt" in result.error.lower()

    def test_execute_with_orchestrator(self, tool, mock_orchestrator):
        """Bound: role defaults come from the orchestrator; no spawn is claimed (step 13: honest result)."""
        result = tool.execute(
            prompt="Write tests for login",
            role="TESTER",
        )
        mock_orchestrator.get_policy.assert_called_once_with("TESTER")
        assert result.success is False
        assert result.result["status"] == "not_implemented"
        assert "agent_id" not in result.result
        assert result.result["role"] == "TESTER"
        assert result.result["tools"] == ["fileops", "bash", "git"]

    def test_execute_without_orchestrator(self, tool):
        """Unbound: built-in role defaults; still no invented agent id or success."""
        tool.orchestrator = None
        result = tool.execute(prompt="Test task", role="CODER")
        assert result.success is False
        assert result.result["status"] == "not_implemented"
        assert "agent_id" not in result.result
        assert "no subagent was created" in result.error


class TestOrchestrator:
    """Test Orchestrator functionality."""

    @pytest.fixture
    def orchestrator(self, temp_dir):
        """Create orchestrator with temp git repo."""
        # Initialize git repo
        subprocess.run(["git", "init", "-b", "main"], cwd=temp_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=temp_dir, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=temp_dir, check=True)
        subprocess.run(["git", "commit", "--allow-empty", "-m", "Initial"], cwd=temp_dir, check=True, capture_output=True)

        orch = Orchestrator(project_root=temp_dir)
        orch._run_subagent = _fake_run  # no model call
        return orch

    @async_test
    async def test_initialize_creates_session(self, orchestrator):
        """Initialize (run by async_test) should create the session directory and history."""
        assert orchestrator.session_dir.exists()
        assert (orchestrator.session_dir / "history.jsonl").exists()

    @async_test
    async def test_initialize_refuses_a_folder_without_git(self, temp_dir):
        with pytest.raises(RuntimeError, match="Not a git repository"):
            await Orchestrator(project_root=temp_dir).initialize()

    @async_test
    async def test_spawn_subagent(self, orchestrator):
        """Spawning subagent should create handle."""
        handle = await orchestrator.spawn_subagent(
            task="Write hello world",
            role="CODER",
        )
        assert isinstance(handle, SubagentHandle)
        assert handle.agent_id.startswith("coder-")
        assert handle.context.role == "CODER"
        assert handle.context.task == "Write hello world"
        assert handle.context.depth == 1

    @async_test
    async def test_spawn_subagent_with_worktree(self, orchestrator):
        """Spawning with worktree should create git worktree."""
        handle = await orchestrator.spawn_subagent(
            task="Test task",
            role="CODER",
            worktree=True,
        )
        assert handle.context.worktree_path != str(orchestrator.project_root)
        assert Path(handle.context.worktree_path).exists()
        # Worktree should be in .worktrees/
        assert ".worktrees" in handle.context.worktree_path

    @async_test
    async def test_spawn_subagent_inherits_depth(self, orchestrator):
        """Subagent should inherit depth from parent."""
        # Create parent context
        parent = AgentContext(
            agent_id="coder-001",
            role="CODER",
            worktree_path=str(orchestrator.project_root),
            session_id="test",
            depth=1,
        )
        handle = await orchestrator.spawn_subagent(
            task="Child task",
            role="TESTER",
            parent_context=parent,
        )
        assert handle.context.depth == 2
        assert handle.context.parent_id == "coder-001"

    @async_test
    async def test_run_agent(self, orchestrator):
        """Running agent should complete task."""
        result = await orchestrator.run_agent(task="Test", role="CODER")
        assert result.success is True and result.output == "fake"

    @async_test
    async def test_create_worktree(self, orchestrator):
        """Creating worktree should work."""
        worktree = await orchestrator._create_worktree("test-agent")
        assert Path(worktree).exists()
        assert "test-agent" in worktree

    @async_test
    async def test_commit_and_merge(self, orchestrator):
        """Commit and merge should work."""
        # Create worktree first
        handle = await orchestrator.spawn_subagent(
            task="Test",
            role="CODER",
            worktree=True,
        )
        worktree_path = handle.context.worktree_path

        # Make a change
        test_file = Path(worktree_path) / "test.txt"
        test_file.write_text("hello")

        result = await orchestrator.commit_and_merge(
            agent_id=handle.agent_id,
            message="Add test file",
        )
        assert result.success is True
        assert result.commit_hash is not None


class TestSubagentHandle:
    """Test SubagentHandle functionality."""

    @pytest.fixture
    def mock_orchestrator(self):
        return Mock()

    def test_handle_creation(self, mock_orchestrator):
        """Handle should store context and orchestrator."""
        context = AgentContext(
            agent_id="test-001",
            role="CODER",
            worktree_path="/tmp/test",
            session_id="session-1",
        )
        handle = SubagentHandle(
            agent_id="test-001",
            context=context,
            _orchestrator=mock_orchestrator,
        )
        assert handle.agent_id == "test-001"
        assert handle.context.role == "CODER"

    @async_test
    async def test_wait(self, mock_orchestrator):
        """Wait should complete when task done."""
        context = AgentContext(
            agent_id="test-001",
            role="CODER",
            worktree_path="/tmp/test",
            session_id="session-1",
        )
        handle = SubagentHandle(
            agent_id="test-001",
            context=context,
            _orchestrator=mock_orchestrator,
        )
        # Simulate completion
        handle._result = {"success": True, "output": "Done"}
        handle._completed.set()
        result = await handle.wait()
        assert result["success"] is True

    @async_test
    async def test_cancel(self, mock_orchestrator):
        """Cancel should cancel the running task."""
        context = AgentContext(
            agent_id="test-001",
            role="CODER",
            worktree_path="/tmp/test",
            session_id="session-1",
        )
        handle = SubagentHandle(
            agent_id="test-001",
            context=context,
            _orchestrator=mock_orchestrator,
        )
        handle._task = asyncio.create_task(asyncio.sleep(60))
        await handle.cancel()
        assert handle._cancelled is True
        assert handle._task.cancelled()


class TestPolicyYaml:
    """Test policy YAML loading."""

    def test_load_policy_file(self, temp_dir):
        """Loading policy.yaml should merge with defaults."""
        yaml_content = """
roles:
  CUSTOM_ROLE:
    model: "test/model"
    model_class: "CUSTOM"
    max_steps: 10
    allowed_tools: ["fileops"]
    sandbox:
      network: "bridge"
      memory: "1G"
    permissions:
      allow: ["fileops:*"]
      deny: ["bash:*"]
"""
        yaml_file = temp_dir / "policy.yaml"
        yaml_file.write_text(yaml_content)

        policies = load_policy_file(yaml_file)

        assert "CUSTOM_ROLE" in policies
        policy = policies["CUSTOM_ROLE"]
        assert policy.model == "test/model"
        assert policy.model_class == "CUSTOM"
        assert policy.max_steps == 10
        assert policy.allowed_tools == ["fileops"]
        assert policy.sandbox.network == "bridge"

    def test_load_missing_file_returns_defaults(self, temp_dir):
        """Missing file should return defaults."""
        policies = load_policy_file(temp_dir / "nonexistent.yaml")
        assert policies == DEFAULT_POLICIES


# Run tests with: pytest tests/test_orchestrator_spawn.py -v
if __name__ == "__main__":
    pytest.main([__file__, "-v"])