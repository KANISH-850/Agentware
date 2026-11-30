import type { OverviewData, RunDetail, RunSummary, SafetyStatus, TraceEvent } from "./types";

let currentOperatorToken = "";

export function setApiOperatorToken(token: string) {
  currentOperatorToken = token.trim();
}

export function getApiOperatorToken(): string {
  return currentOperatorToken;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers || {});
  if (currentOperatorToken && !headers.has("X-Operator-Token")) {
    headers.set("X-Operator-Token", currentOperatorToken);
  }
  const resp = await fetch(url, { ...init, headers });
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

export function getRunReceipt(runId: string): Promise<Record<string, unknown>> {
  return fetchJson<Record<string, unknown>>(`/api/runs/${encodeURIComponent(runId)}/receipt`);
}

export function setKillSwitch(active: boolean, operatorToken?: string): Promise<{ active: boolean }> {
  const token = operatorToken || currentOperatorToken;
  return fetchJson<{ active: boolean }>("/api/kill-switch", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { "X-Operator-Token": token } : {}),
    },
    body: JSON.stringify({ active }),
  });
}

export function cancelRun(runId: string, operatorToken?: string): Promise<{ run_id: string; state: string }> {
  const token = operatorToken || currentOperatorToken;
  return fetchJson<{ run_id: string; state: string }>(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
    headers: {
      ...(token ? { "X-Operator-Token": token } : {}),
    },
  });
}

export function subscribeRunEvents(
  runId: string,
  onEvent: (event: TraceEvent) => void,
  onStatusChange: (status: "connected" | "reconnecting" | "closed") => void,
  operatorToken?: string,
  onAuthFailure?: () => void
): () => void {
  let closed = false;
  let controller: AbortController | null = null;
  let retryMs = 1000;
  let retryTimer: number | null = null;
  let lastEventId: string | null = null;
  const seenEventKeys = new Set<string>();

  const scheduleReconnect = () => {
    if (closed) return;
    onStatusChange("reconnecting");
    retryTimer = window.setTimeout(() => {
      retryMs = Math.min(retryMs * 2, 15000);
      void connect();
    }, retryMs);
  };

  const processFrame = (rawFrame: string) => {
    if (!rawFrame.trim()) return;
    let eventId: string | null = null;
    const dataLines: string[] = [];

    for (const line of rawFrame.split(/\r?\n/)) {
      if (line.startsWith(":")) continue; // SSE comment
      if (line.startsWith("id:")) {
        eventId = line.slice(3).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).replace(/^ /, ""));
      }
    }

    if (dataLines.length === 0) return;
    const dataStr = dataLines.join("\n");
    if (eventId) {
      lastEventId = eventId;
    }
    const dedupeKey = eventId || dataStr;
    if (seenEventKeys.has(dedupeKey)) return;
    seenEventKeys.add(dedupeKey);

    try {
      const parsed = JSON.parse(dataStr) as TraceEvent;
      onEvent(parsed);
    } catch {
      // Ignore malformed SSE payload
    }
  };

  const connect = async () => {
    if (closed) return;
    const token = (operatorToken || currentOperatorToken).trim();
    if (!token) {
      onStatusChange("closed");
      return;
    }

    controller = new AbortController();
    const headers: Record<string, string> = {
      Accept: "text/event-stream",
      "X-Operator-Token": token,
    };
    if (lastEventId) {
      headers["Last-Event-ID"] = lastEventId;
    }

    try {
      const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}/events`, {
        method: "GET",
        headers,
        signal: controller.signal,
      });

      if (resp.status === 401 || resp.status === 403) {
        closed = true;
        onStatusChange("closed");
        onAuthFailure?.();
        return;
      }

      if (!resp.ok || !resp.body) {
        scheduleReconnect();
        return;
      }

      onStatusChange("connected");
      retryMs = 1000;

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (!closed) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        // Split on double newline (LF or CRLF)
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() || "";
        for (const frame of parts) {
          processFrame(frame);
        }
      }

      // Flush remaining decoder bytes
      buffer += decoder.decode();
      if (buffer.trim()) {
        processFrame(buffer);
      }

      if (!closed) {
        scheduleReconnect();
      } else {
        onStatusChange("closed");
      }
    } catch (err) {
      if (closed || (err instanceof DOMException && err.name === "AbortError")) {
        onStatusChange("closed");
        return;
      }
      scheduleReconnect();
    }
  };

  void connect();

  return () => {
    closed = true;
    if (retryTimer !== null) {
      window.clearTimeout(retryTimer);
      retryTimer = null;
    }
    controller?.abort();
    onStatusChange("closed");
  };
}
