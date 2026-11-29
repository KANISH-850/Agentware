# BuildSentry — Deployment & Recovery Runbook

**System:** BuildSentry  
**Track:** Developer Workflow  
**Deployment Model:** Local Production / Single-Host Containerized Server  

---

## 1. Production Architecture Overview

BuildSentry comprises four coordinated processes:
1. **FastAPI Application (`:8000`):** Core REST API, SSE streaming, SQLite persistence, and state machine orchestrator.
2. **Background Job Worker:** Polls SQLite job queue and executes autonomous triage without blocking web threads.
3. **Restricted Webhook Proxy (`:8001`):** Ingress firewall that exposes ONLY `POST /webhooks/github` to the public tunnel, blocking all administrative routes.
4. **Secure Ingress Tunnel (ngrok):** Encrypted HTTPS tunnel forwarding GitHub webhook deliveries to the proxy.

---

## 2. Startup Commands

```powershell
# 1. Start Core Backend + Worker
.\.venv\Scripts\python.exe -m uvicorn pr_guardian.api.app:create_app --factory --host 127.0.0.1 --port 8000

# 2. Start Frontend UI
cd frontend; npm run dev

# 3. Start Restricted Ingress Proxy
.\.venv\Scripts\python.exe -m uvicorn pr_guardian.api.webhook_proxy:app --host 127.0.0.1 --port 8001

# 4. Start Ingress Tunnel
ngrok http 8001
```

---

## 3. Failure & Crash Recovery

- **Worker Crash / Sudden Kill:**  
  Jobs in progress remain recorded in SQLite. Upon server restart, `Database.recover_stale_jobs()` resets uncompleted runs to `RECEIVED` or `FAILED` with audit logs, preventing orphaned state.
- **Persistent Emergency Stop:**  
  If the kill switch was engaged prior to a crash or restart, `AppContainer` restores `kill_switch = true` from SQLite `system_settings`, preventing runs from executing until explicitly unlocked by an authorized operator.
- **Docker Cleanup:**  
  If a container is interrupted, disposable containers are labeled `pr-guardian-sbx-<uuid>` and can be cleaned via:
  ```powershell
  docker rm -f $(docker ps -aq --filter "name=pr-guardian-sbx-")
  ```
