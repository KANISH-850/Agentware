import type { OverviewData, RunDetail, RunSummary, SafetyStatus, TraceEvent } from "./types";

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`${resp.status} ${resp.statusText}: ${text}`);
  }
  return (await resp.json()) as T;
}

export function getOverview(): Promise<OverviewData> {
  return fetchJson<OverviewData>("/api/overview");
}

export function getSafetyStatus(): Promise<SafetyStatus> {
  return fetchJson<SafetyStatus>("/api/safety");
}

export function listRuns(limit = 50): Promise<RunSummary[]> {
  return fetchJson<RunSummary[]>(`/api/runs?limit=${limit}`);
}

export function getRunDetail(runId: string): Promise<RunDetail> {
  return fetchJson<RunDetail>(`/api/runs/${encodeURIComponent(runId)}`);
}

export function setKillSwitch(active: boolean, operatorToken: string): Promise<{ active: boolean }> {
  return fetchJson<{ active: boolean }>("/api/kill-switch", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Operator-Token": operatorToken,
    },
    body: JSON.stringify({ active }),
  });
}

export function cancelRun(runId: string, operatorToken: string): Promise<{ run_id: string; state: string }> {
  return fetchJson<{ run_id: string; state: string }>(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
    headers: {
      "X-Operator-Token": operatorToken,
    },
  });
}

export function subscribeRunEvents(
  runId: string,
  onEvent: (event: TraceEvent) => void,
  onStatusChange: (status: "connected" | "reconnecting" | "closed") => void
): () => void {
  let closed = false;
  let source: EventSource | null = null;
  let retryMs = 1000;
  let retryTimer: number | null = null;

  const connect = () => {
    if (closed) return;
    source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events`);
    onStatusChange("connected");

    const handleMessage = (ev: MessageEvent<string>) => {
      retryMs = 1000;
      try {
        const parsed = JSON.parse(ev.data) as TraceEvent;
        onEvent(parsed);
      } catch {
        // Ignore malformed SSE payload
      }
    };

    const eventTypes = [
      "RUN_STARTED",
      "STATE_TRANSITION",
      "TOOL_CALL",
      "TOOL_ERROR",
      "WEBHOOK_RECEIVED",
      "KILL_SWITCH_ACTIVATED",
      "STARTUP_RECOVERY",
      "RUN_FINISHED",
    ];
    for (const type of eventTypes) {
      source.addEventListener(type, handleMessage as EventListener);
    }
    source.onmessage = handleMessage;

    source.onerror = () => {
      source?.close();
      if (closed) return;
      onStatusChange("reconnecting");
      retryTimer = window.setTimeout(() => {
        retryMs = Math.min(retryMs * 2, 10000);
        connect();
      }, retryMs);
    };
  };

  connect();

  return () => {
    closed = true;
    if (retryTimer !== null) window.clearTimeout(retryTimer);
    source?.close();
    onStatusChange("closed");
  };
}
