# BuildSentry — Application Security & Threat Model Audit

**Audit Date:** 2026-11-28  
**Frameworks Referenced:** OWASP Top 10, OWASP API Security Top 10, OWASP LLM Applications Guidance  

---

## 1. Threat Modeling & OWASP Review

| Category | Applicable Risk | BuildSentry Defensive Countermeasure | Verified Status |
|---|---|---|---|
| **LLM01: Prompt Injection** | Hostile instructions in PR descriptions or comments | All external data wrapped in `<<<UNTRUSTED_DATA>>>` delimiters; model given passive data instructions; policy enforced in Python | **PASS** |
| **LLM02: Insecure Output Handling** | Malicious patch diffs or command execution | Candidate patches validated by `PolicyEngine.validate_patch`; arbitrary shell commands blocked; Docker sandbox runs predefined Pytest only | **PASS** |
| **LLM06: Sensitive Info Disclosure** | API keys or tokens in agent logs | `redact_secrets()` sanitizes traces and error outputs before SQLite storage or SSE streaming | **PASS** |
| **API1: Broken Object Level Auth** | Accessing unauthorized GitHub repositories | `GITHUB_ALLOWED_REPOS` and `REMEDIATION_ALLOWED_REPOS` fail closed on any non-allowlisted repo | **PASS** |
| **API2: Broken Authentication** | Unauthorized access to kill switch or cancel endpoints | `X-Operator-Token` / `Bearer` required for `/api/kill-switch` and `/api/runs/{id}/cancel` (`401 Unauthorized`) | **PASS** |
| **API8: Security Misconfiguration** | Administrative routes exposed to the public internet | Restricted webhook proxy (`:8001`) forwards only `POST /webhooks/github` and blocks `/health`, `/docs`, `/api/*` | **PASS** |
| **A01: Broken Access Control** | Overwriting protected branches (`main`, `prod`) | `PROTECTED_BRANCHES` and `ALLOWED_FIX_BRANCH_PREFIXES` prevent modifying protected branches | **PASS** |
| **A03: Injection (SQL / Command)** | Command injection via sandbox arguments | Predefined commands only (`ALLOWED_PYTEST_PREFIXES`); shell metacharacters (`;`, `&&`, `|`, `` ` ``) strictly rejected | **PASS** |
| **A05: Security Misconfiguration** | Unrestricted webhook payloads | Raw-body HMAC-SHA256 constant-time verification; duplicate delivery IDs deduplicated in SQLite | **PASS** |

---

## 2. Docker Sandbox Security Matrix

- **Network:** `--network=none` (Container cannot make outbound socket connections; verified empirically).
- **User Privileges:** Non-root `--user 10001:10001`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`.
- **Filesystem Isolation:** Root filesystem `--read-only`, `/workspace` mounted as read-only bind mount, writable `/tmp` mounted with `noexec,nosuid,size=64m`.
- **Resource Limits:** Memory limit capped (`512m`), CPU quota capped (`100000`), PIDs limit (`64`), hard execution timeout enforced.
- **Container Cleanup:** `docker rm -f` executed in `finally` block; zero leftover containers verified.
