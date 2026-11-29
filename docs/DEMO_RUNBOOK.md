# PR Guardian — Demo & Verification Runbook

## 1. Prerequisites
- Windows / WSL2 with Docker Desktop running (`docker info` succeeds)
- Python 3.13 (`py -3`) with `.venv` created and `pip install -e ".[dev]"` + `google-genai` installed
- Node.js 24+ & npm in `frontend/` (`npm install` completed)
- Built sandbox image:
  ```powershell
  docker build -t pr-guardian-sandbox:latest -f docker/Dockerfile.sandbox docker
  ```

## 2. Configure Environment (`.env`)
```powershell
Copy-Item .env.example .env
```
For local/judge demo mode without live GitHub credentials, set:
- `GITHUB_ALLOWED_REPOS=owner/test-repo`
- `ALLOW_DEV_REPLAY=true`
- `OPERATOR_API_TOKEN=pr-guardian-local-operator`

## 3. Start Backend & Frontend
Terminal 1 (FastAPI Backend):
```powershell
.\.venv\Scripts\python.exe -m uvicorn pr_guardian.api.app:create_app --factory --host 127.0.0.1 --port 8000
```
Terminal 2 (React + Tailwind Dashboard):
```powershell
cd frontend
npm run dev
```
Open `http://localhost:5173`.

## 4. Local Simulated Event Replay (Clearly Labeled)
```powershell
$payload = '{"action":"opened","sender":{"login":"dev"},"repository":{"full_name":"owner/test-repo"},"pull_request":{"number":1,"head":{"sha":"abc1234","ref":"fix/demo","repo":{"full_name":"owner/test-repo"}},"base":{"ref":"main"}}}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/dev/replay-webhook" `
  -Headers @{"X-GitHub-Event"="pull_request"; "X-GitHub-Delivery"="demo-1"} `
  -ContentType "application/json" -Body $payload
```

## 5. Test Authenticated Global Kill Switch
```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/kill-switch" `
  -Headers @{"X-Operator-Token"="pr-guardian-local-operator"} `
  -ContentType "application/json" -Body '{"active":true}'
```
Reset when ready:
```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/kill-switch" `
  -Headers @{"X-Operator-Token"="pr-guardian-local-operator"} `
  -ContentType "application/json" -Body '{"active":false}'
```

## 6. Run Full Verification Suite
```powershell
cd frontend; npm run typecheck; npm run build; cd ..
.\.venv\Scripts\python.exe -m pytest -v
```
