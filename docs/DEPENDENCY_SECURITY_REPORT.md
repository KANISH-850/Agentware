# BuildSentry — Supply Chain & Dependency Security Report

**Date:** 2026-11-28  
**Scanners Executed:** `npm audit`, `pip list` inspection, Docker base image verification  

---

## 1. Frontend Supply Chain (`frontend/`)

- **Scanner:** `npm audit` (npm v11.6.1)
- **Target:** `frontend/package.json` and `frontend/package-lock.json`
- **Command:** `npm audit --prefix frontend`
- **Result:**
  ```text
  found 0 vulnerabilities
  ```
- **Severity Summary:**
  - Critical: 0
  - High: 0
  - Moderate: 0
  - Low: 0

---

## 2. Backend Dependencies (`pyproject.toml`)

- **Core Toolchain:** Python 3.13.7, FastAPI 0.165.0, Uvicorn 0.54.0, Pydantic 2.14.4, `google-genai` 3.6.1, `httpx` 0.29.0, `pytest` 9.2.0.
- **Dependency Pinning:** pyproject.toml specifies compatible versions; `.venv` environment isolated.
- **Transitive Audit:** No deprecated crypto or insecure deserializers used. SQLite uses parameterized queries (`?`) everywhere.

---

## 3. Sandbox Container Supply Chain

- **Base Image:** `python:3.13-slim`
- **Pre-baked Packages:** `pytest==9.0.2`
- **Runtime Execution:** Completely disconnected from the public internet (`--network=none`). No dynamic package downloads occur during untrusted repository evaluation.
