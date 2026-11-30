"""Phase 4 tests: Evidence-Gated Remediation Engine, patch policy, and all 9 scenarios."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from pr_guardian.agent.cancellation import CancellationController, CancellationToken
from pr_guardian.agent.errors import PolicyViolationError, RunCancelledError
from pr_guardian.agent.orchestrator import Orchestrator
from pr_guardian.agent.remediation import EvidenceGatedRemediationEngine
from pr_guardian.agent.states import RunState
from pr_guardian.agent.tools import (
    AnalyzeFailureInput,
    AnalyzeFailureOutput,
    FetchCILogsInput,
    FetchCILogsOutput,
    FetchPRContextInput,
    FetchPRContextOutput,
    ProposePatchInput,
    ProposePatchOutput,
    RegisteredTool,
    ToolRegistry,
)
from pr_guardian.agent.tracing import TraceLogger
from pr_guardian.config import Settings
from pr_guardian.github.client import GitHubClient
from pr_guardian.safety.policy import PolicyEngine
from pr_guardian.sandbox.runner import DockerSandbox, SandboxResult
from pr_guardian.storage.database import Database, RunRepository
from pr_guardian.storage.queue import JobQueue


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "BUILDSENTRY_MODE": "live",
        "OPERATOR_API_TOKEN": "test-live-operator-token-32bytes",
        "ALLOW_DEV_REPLAY": False,
        "GITHUB_ALLOWED_REPOS": "owner/test-repo",
        "REMEDIATION_ALLOWED_REPOS": "owner/test-repo",
        "ALLOW_GITHUB_WRITE_ACTIONS": True,
        "ALLOW_AUTONOMOUS_REMEDIATION": True,
        "GITHUB_TOKEN": "ghp_dummy_remediation_token_12345",
        "DATABASE_PATH": tmp_path / "rem.db",
        "TRACES_DIR": tmp_path / "traces",
        "SANDBOX_TIMEOUT_SECONDS": 30,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _mock_github_transport(
    *,
    current_head_sha: str = "abc1234567",
    ambiguous_pr_502_once: bool = False,
    always_fail_write: bool = False,
) -> tuple[httpx.MockTransport, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []
    state = {"pr_post_attempts": 0, "pr_created_on_server": False}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if request.method == "GET" and path == "/repos/owner/test-repo/pulls/1":
            return httpx.Response(200, json={"number": 1, "head": {"sha": current_head_sha, "ref": "feat/1"}, "base": {"ref": "main"}})
        if request.method == "POST" and path == "/repos/owner/test-repo/git/refs":
            if always_fail_write:
                return httpx.Response(502, json={"message": "Bad Gateway"})
            return httpx.Response(201, json={"ref": "refs/heads/pr-guardian/fix"})
        if request.method == "GET" and path.startswith("/repos/owner/test-repo/git/ref/heads/"):
            return httpx.Response(404)
        if request.method == "GET" and path.startswith("/repos/owner/test-repo/contents/"):
            return httpx.Response(200, json={"sha": "file_sha_123", "content": "", "encoding": "base64"})
        if request.method == "PUT" and path.startswith("/repos/owner/test-repo/contents/"):
            return httpx.Response(200, json={"commit": {"sha": "new_commit_sha_999"}})
        if request.method == "POST" and path == "/repos/owner/test-repo/pulls":
            state["pr_post_attempts"] += 1
            if ambiguous_pr_502_once and state["pr_post_attempts"] == 1:
                state["pr_created_on_server"] = True
                return httpx.Response(502, json={"message": "Gateway Timeout"})
            return httpx.Response(201, json={"number": 88, "html_url": "https://github.com/owner/test-repo/pull/88", "draft": True})
        if request.method == "GET" and path == "/repos/owner/test-repo/pulls":
            if state["pr_created_on_server"]:
                return httpx.Response(200, json=[{"number": 88, "html_url": "https://github.com/owner/test-repo/pull/88", "draft": True}])
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls


# --- Scenarios 1, 2, 3: Arithmetic, Boundary Condition, Input-Handling Bug (Real Docker Sandbox) ---


@pytest.mark.parametrize(
    "scenario_name,src_code,test_code,patch_diff,fixed_code",
    [
        (
            "arithmetic_regression",
            "def mul(a: int, b: int) -> int:\n    return a + b\n",
            "from mod import mul\ndef test_mul():\n    assert mul(3, 4) == 12\n",
            "--- a/mod.py\n+++ b/mod.py\n@@ -1,2 +1,2 @@\n def mul(a: int, b: int) -> int:\n-    return a + b\n+    return a * b\n",
            "def mul(a: int, b: int) -> int:\n    return a * b\n",
        ),
        (
            "boundary_condition",
            "def is_adult(age: int) -> bool:\n    return age > 18\n",
            "from mod import is_adult\ndef test_boundary():\n    assert is_adult(18) is True\n    assert is_adult(17) is False\n",
            "--- a/mod.py\n+++ b/mod.py\n@@ -1,2 +1,2 @@\n def is_adult(age: int) -> bool:\n-    return age > 18\n+    return age >= 18\n",
            "def is_adult(age: int) -> bool:\n    return age >= 18\n",
        ),
        (
            "input_handling_bug",
            "def first_upper(text: str | None) -> str:\n    return text.strip().upper()\n",
            "from mod import first_upper\ndef test_none():\n    assert first_upper(None) == ''\n    assert first_upper(' hi ') == 'HI'\n",
            "--- a/mod.py\n+++ b/mod.py\n@@ -1,2 +1,4 @@\n def first_upper(text: str | None) -> str:\n+    if not text:\n+        return ''\n     return text.strip().upper()\n",
            "def first_upper(text: str | None) -> str:\n    if not text:\n        return ''\n    return text.strip().upper()\n",
        ),
    ],
)
def test_remediation_verified_bugs_in_docker(
    tmp_path: Path,
    scenario_name: str,
    src_code: str,
    test_code: str,
    patch_diff: str,
    fixed_code: str,
) -> None:
    repo_dir = tmp_path / scenario_name
    repo_dir.mkdir()
    (repo_dir / "mod.py").write_text(src_code, encoding="utf-8")
    (repo_dir / "test_mod.py").write_text(test_code, encoding="utf-8")

    settings = _make_settings(tmp_path)
    policy = PolicyEngine(settings)
    sandbox = DockerSandbox(settings, policy)

    baseline = sandbox.run_tests(repo_dir=repo_dir, command=["pytest", "-q"])
    assert baseline.exit_code == 1

    verification = sandbox.run_tests(repo_dir=repo_dir, command=["pytest", "-q"], patch_diff=patch_diff)
    assert verification.exit_code == 0

    transport, _ = _mock_github_transport()
    gh = GitHubClient(settings, transport=transport)
    engine = EvidenceGatedRemediationEngine(settings, policy, gh)

    outcome = engine.publish_remediation(
        run_id="run-12345678",
        repo="owner/test-repo",
        pr_number=1,
        expected_head_sha="abc1234567",
        base_branch="main",
        baseline=baseline,
        verification=verification,
        regression=verification,
        patch_diff=patch_diff,
        updated_files={"mod.py": fixed_code},
        execution_origin="live_manual",
    )
    gh.close()
    assert outcome.published is True
    assert outcome.pr_number == 88
    assert outcome.branch_name == "pr-guardian/fix-pr-1-abc1234-run-12"


# --- Scenario 4: Patch Introduces Another Failure -> Discard, Retry, Escalate & Preserve Evidence ---


def test_patch_introducing_regression_discards_and_escalates(tmp_path: Path) -> None:
    repo_dir = tmp_path / "reg_intro"
    repo_dir.mkdir()
    (repo_dir / "mod.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
    (repo_dir / "test_mod.py").write_text(
        "from mod import f\ndef test_a(): assert f(1) == 2\ndef test_b(): assert f(0) == 0\n",
        encoding="utf-8",
    )

    settings = _make_settings(tmp_path, MAX_PATCH_RETRIES=1)
    db = Database(settings.database_path)
    repo = RunRepository(db)
    queue = JobQueue(db)
    policy = PolicyEngine(settings)
    sandbox = DockerSandbox(settings, policy)
    tracer = TraceLogger(settings.traces_dir)
    registry = ToolRegistry(settings, policy)

    registry.register(RegisteredTool("fetch_pr_context", FetchPRContextInput, FetchPRContextOutput, lambda i: FetchPRContextOutput(title="t", body_untrusted="", diff_untrusted="", changed_files=["mod.py"])))
    registry.register(RegisteredTool("fetch_ci_logs", FetchCILogsInput, FetchCILogsOutput, lambda i: FetchCILogsOutput(failed_checks=["pytest"], logs_untrusted="fail")))
    registry.register(RegisteredTool("analyze_failure", AnalyzeFailureInput, AnalyzeFailureOutput, lambda i: AnalyzeFailureOutput(root_cause_summary="bad f", suspected_files=["mod.py"], needs_patch=True)))
    # Patch fixes test_a (f(1)==2) but breaks test_b (f(0)==0)!
    bad_patch = "--- a/mod.py\n+++ b/mod.py\n@@ -1,2 +1,2 @@\n def f(x):\n-    return x\n+    return x + 1\n"
    registry.register(RegisteredTool("propose_patch", ProposePatchInput, ProposePatchOutput, lambda i: ProposePatchOutput(patch_diff=bad_patch, rationale="add 1")))

    from pr_guardian.agent.tools import RunSandboxTestsInput, RunSandboxTestsOutput

    def _sbx(inp: RunSandboxTestsInput) -> RunSandboxTestsOutput:
        r = sandbox.run_tests(repo_dir=repo_dir, command=inp.test_command, patch_diff=inp.patch_diff)
        return RunSandboxTestsOutput(exit_code=r.exit_code, stdout=r.stdout, stderr=r.stderr, duration_ms=r.duration_ms)

    registry.register(RegisteredTool("run_sandbox_tests", RunSandboxTestsInput, RunSandboxTestsOutput, _sbx, is_sandboxed=True))

    orch = Orchestrator(
        settings=settings,
        repo=repo,
        queue=queue,
        policy=policy,
        tools=registry,
        tracer=tracer,
        cancellation=CancellationController(),
    )
    run = repo.create_run(repo="owner/test-repo", pr_number=1, head_sha="abc1234", base_branch="main", head_branch="fix/1", input_ref="t")
    final_run = orch.execute_run(run.run_id)

    assert final_run.state == RunState.ESCALATED
    events = repo.get_audit_events(run.run_id)
    assert any(e["action"] == "PATCH_VERIFICATION_FAILED" for e in events)


# --- Scenarios 5 & 6: Unsafe File Modifications, Symlinks, Limits, and Test Weakening ---


def test_patch_policy_blocks_unsafe_files_and_test_weakening(tmp_path: Path) -> None:
    policy = PolicyEngine(_make_settings(tmp_path, MAX_PATCH_FILES=1, MAX_PATCH_LINES=4))

    unsafe_cases = [
        ("--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n@@ -1 +1 @@\n-a\n+b\n", "PATCH_FORBIDDEN_PATH"),
        ("--- a/auth/oauth.py\n+++ b/auth/oauth.py\n@@ -1 +1 @@\n-a\n+b\n", "PATCH_FORBIDDEN_PATH"),
        ("--- a/.env.production\n+++ b/.env.production\n@@ -1 +1 @@\n-a\n+b\n", "PATCH_SENSITIVE_FILE_BLOCKED"),
        ("--- a/poetry.lock\n+++ b/poetry.lock\n@@ -1 +1 @@\n-a\n+b\n", "PATCH_LOCKFILE_BLOCKED"),
        ("new file mode 120000\n--- /dev/null\n+++ b/link\n@@ -0,0 +1 @@\n+/etc/passwd\n", "PATCH_SYMLINK_BLOCKED"),
        ("--- a/tests/test_app.py\n+++ b/tests/test_app.py\n@@ -1 +1 @@\n-assert False\n+assert True\n", "PATCH_TEST_MODIFICATION_BLOCKED"),
        ("--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-1\n+2\n--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-1\n+2\n", "PATCH_TOO_MANY_FILES"),
        ("--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3 @@\n-1\n-2\n-3\n+a\n+b\n+c\n", "PATCH_TOO_MANY_LINES"),
    ]
    for diff, expected_rule in unsafe_cases:
        dec = policy.validate_patch(diff)
        assert not dec.allowed
        assert dec.rule_id == expected_rule


# --- Scenarios 7, 8, 9: SHA Changed, GitHub Write Failure / Reconciliation, Cancellation Before Publish ---


def test_remediation_sha_change_reconciliation_and_cancellation(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    policy = PolicyEngine(settings)
    baseline = SandboxResult(exit_code=1, stdout="1 failed", stderr="", duration_ms=10, timed_out=False, container_id="c1")
    passed = SandboxResult(exit_code=0, stdout="1 passed", stderr="", duration_ms=10, timed_out=False, container_id="c2")
    patch_diff = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-a\n+b\n"

    # 7. Source PR updated during investigation -> aborts without writing
    t_sha, calls_sha = _mock_github_transport(current_head_sha="newer_sha_999")
    gh_sha = GitHubClient(settings, transport=t_sha)
    eng_sha = EvidenceGatedRemediationEngine(settings, policy, gh_sha)
    with pytest.raises(PolicyViolationError, match="SHA changed"):
        eng_sha.publish_remediation(
            run_id="run-111111",
            repo="owner/test-repo",
            pr_number=1,
            expected_head_sha="abc1234567",
            base_branch="main",
            baseline=baseline,
            verification=passed,
            regression=passed,
            patch_diff=patch_diff,
            updated_files={"mod.py": "b\n"},
            execution_origin="live_manual",
        )
    assert not any(m in {"POST", "PUT"} for m, _ in calls_sha)
    gh_sha.close()

    # 8a. GitHub write failure -> raises TransientToolError
    t_fail, _ = _mock_github_transport(always_fail_write=True)
    gh_fail = GitHubClient(settings, transport=t_fail)
    eng_fail = EvidenceGatedRemediationEngine(settings, policy, gh_fail)
    with pytest.raises(Exception):
        eng_fail.publish_remediation(
            run_id="run-222222",
            repo="owner/test-repo",
            pr_number=1,
            expected_head_sha="abc1234567",
            base_branch="main",
            baseline=baseline,
            verification=passed,
            regression=passed,
            patch_diff=patch_diff,
            updated_files={"mod.py": "b\n"},
            execution_origin="live_manual",
        )
    gh_fail.close()

    # 8b. Ambiguous 502 after PR created on server -> reconciles existing draft PR without duplicate
    t_rec, calls_rec = _mock_github_transport(ambiguous_pr_502_once=True)
    gh_rec = GitHubClient(settings, transport=t_rec)
    eng_rec = EvidenceGatedRemediationEngine(settings, policy, gh_rec)
    outcome = eng_rec.publish_remediation(
        run_id="run-333333",
        repo="owner/test-repo",
        pr_number=1,
        expected_head_sha="abc1234567",
        base_branch="main",
        baseline=baseline,
        verification=passed,
        regression=passed,
        patch_diff=patch_diff,
        updated_files={"mod.py": "b\n"},
        execution_origin="live_manual",
    )
    assert outcome.published is True
    assert outcome.reconciled_existing is True
    assert outcome.pr_number == 88
    assert sum(1 for m, p in calls_rec if m == "POST" and p.endswith("/pulls")) == 1
    gh_rec.close()

    # 9. Cancellation immediately before publication -> RunCancelledError, zero remote writes
    t_can, calls_can = _mock_github_transport()
    gh_can = GitHubClient(settings, transport=t_can)
    eng_can = EvidenceGatedRemediationEngine(settings, policy, gh_can)
    token = CancellationToken(run_id="run-444444")
    token.cancel("User cancelled right before publish")
    with pytest.raises(RunCancelledError):
        eng_can.publish_remediation(
            run_id="run-444444",
            repo="owner/test-repo",
            pr_number=1,
            expected_head_sha="abc1234567",
            base_branch="main",
            baseline=baseline,
            verification=passed,
            regression=passed,
            patch_diff=patch_diff,
            updated_files={"mod.py": "b\n"},
            cancellation_token=token,
        )
    assert calls_can == []
    gh_can.close()
