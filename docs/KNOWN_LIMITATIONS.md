# Known Limitations — PR Guardian

1. **External Credentials Not Configured in Local Environment**:
   - `GEMINI_API_KEY`, `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, and `GITHUB_ALLOWED_REPOS` are not configured in `.env` on this host. Live Gemini API calls (`test_live_gemini_structured_plan`) and live GitHub.com webhook/PR operations remain unverified against external servers until credentials are supplied.
2. **Python/Pytest MVP Sandbox Scope**:
   - `DockerSandbox` supports Python/Pytest repositories using the pinned `pr-guardian-sandbox:latest` image (`python:3.13-slim`, `pytest==9.0.2`). Non-Python repositories (e.g., Node.js/TypeScript, docs-only repos) cleanly escalate as `UNSUPPORTED`.
3. **Network-Disabled Sandbox Dependency Constraint**:
   - Because `--network=none` is enforced during untrusted test execution, repositories requiring third-party packages beyond the pinned sandbox image must have dependencies pre-baked into the image or vendored.
4. **Live Repo Workspace Staging**:
   - `build_container()` currently initializes `DockerSandbox` without a live GitHub tarball/clone `workspace_resolver`, defaulting to `Path.cwd()` when not provided by a test harness. Production live-repo runs require adding a shallow-fetch workspace stager pinned to `head_sha`.
5. **Autonomous Draft PR Wiring**:
   - `EvidenceGatedRemediationEngine` is implemented and verified in `tests/test_remediation.py`, but is not yet automatically invoked inside `Orchestrator._execute_state(REPORTING)`.
6. **Windows `PATH` Note**:
   - On this Windows host, `python` and `pip` are not in system `PATH`; use `.\.venv\Scripts\python.exe` or `py -3`.
