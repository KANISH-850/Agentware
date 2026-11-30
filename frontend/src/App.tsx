import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileCode2,
  GitPullRequest,
  Lock,
  OctagonAlert,
  RefreshCw,
  Search,
  Shield,
  Terminal,
  XCircle,
} from "lucide-react";
import {
  cancelRun,
  getOverview,
  getRunDetail,
  getSafetyStatus,
  listRuns,
  setApiOperatorToken,
  setKillSwitch,
  subscribeRunEvents,
} from "./api";
import type { OverviewData, RunDetail, RunSummary, SafetyStatus, TraceEvent } from "./types";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "ESCALATED", "CANCELLED"]);

function stateBadgeClass(state: string): string {
  if (state === "COMPLETED") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
  if (state === "FAILED" || state === "CANCELLED") return "bg-red-500/15 text-red-300 border-red-500/30";
  if (state === "ESCALATED") return "bg-amber-500/15 text-amber-300 border-amber-500/30";
  return "bg-cyan-500/15 text-cyan-300 border-cyan-500/30";
}

function formatElapsed(createdAt: string, completedAt: string | null, nowMs: number): string {
  const start = Date.parse(createdAt);
  if (Number.isNaN(start)) return "—";
  const end = completedAt ? Date.parse(completedAt) : nowMs;
  const secs = Math.max(0, (end - start) / 1000);
  return `${secs.toFixed(1)}s`;
}

export default function App() {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [safety, setSafety] = useState<SafetyStatus | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => {
    return new URLSearchParams(window.location.search).get("run") || localStorage.getItem("prg_selected_run");
  });
  const [selectedRun, setSelectedRun] = useState<RunDetail | null>(null);
  const [liveEvents, setLiveEvents] = useState<TraceEvent[]>([]);
  const [sseStatus, setSseStatus] = useState<"connected" | "reconnecting" | "closed">("closed");
  const [tokenInput, setTokenInput] = useState<string>("");
  const [operatorToken, setOperatorToken] = useState<string>("");
  const [auditSearch, setAuditSearch] = useState("");
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const sessionGenRef = useRef<number>(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  const handleLogout = useCallback(() => {
    sessionGenRef.current += 1;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setOperatorToken("");
    setTokenInput("");
    setApiOperatorToken("");
    setOverview(null);
    setSafety(null);
    setRuns([]);
    setSelectedRun(null);
    setLiveEvents([]);
    setSseStatus("closed");
    setErrorBanner(null);
  }, []);

  const handleLogin = useCallback(() => {
    const trimmed = tokenInput.trim();
    if (!trimmed) return;
    sessionGenRef.current += 1;
    setApiOperatorToken(trimmed);
    setOperatorToken(trimmed);
    setErrorBanner(null);
  }, [tokenInput]);

  useEffect(() => {
    // Clear any legacy persisted operator token from localStorage/sessionStorage
    try {
      localStorage.removeItem("prg_operator_token");
      sessionStorage.removeItem("prg_operator_token");
    } catch {
      // Ignore storage access errors
    }
  }, []);

  const refreshAll = useCallback(async () => {
    if (!operatorToken) return;
    const gen = sessionGenRef.current;
    try {
      const [ov, sf, rn] = await Promise.all([getOverview(), getSafetyStatus(), listRuns(50)]);
      if (gen !== sessionGenRef.current) return;
      setOverview(ov);
      setSafety(sf);
      setRuns(rn);
      if (!selectedRunId && rn.length > 0) {
        setSelectedRunId(rn[0].run_id);
      }
      setErrorBanner(null);
    } catch (err) {
      if (gen !== sessionGenRef.current) return;
      const msg = err instanceof Error ? err.message : "Failed to reach backend API";
      if (msg.startsWith("401 ") || msg.startsWith("403 ")) {
        handleLogout();
        setErrorBanner("Authentication failed or expired. Please sign in with a valid operator token.");
      } else {
        setErrorBanner(msg);
      }
    }
  }, [operatorToken, selectedRunId, handleLogout]);

  useEffect(() => {
    if (!operatorToken) return;
    void refreshAll();
    const poll = window.setInterval(() => {
      void refreshAll();
    }, 5000);
    return () => window.clearInterval(poll);
  }, [operatorToken, refreshAll]);

  useEffect(() => {
    const tick = window.setInterval(() => setNowMs(Date.now()), 500);
    return () => window.clearInterval(tick);
  }, []);

  useEffect(() => {
    if (!operatorToken || !selectedRunId) {
      setSelectedRun(null);
      setLiveEvents([]);
      return;
    }
    localStorage.setItem("prg_selected_run", selectedRunId);
    const url = new URL(window.location.href);
    url.searchParams.set("run", selectedRunId);
    window.history.replaceState({}, "", url.toString());

    const gen = sessionGenRef.current;
    void getRunDetail(selectedRunId)
      .then((detail) => {
        if (gen !== sessionGenRef.current) return;
        setSelectedRun(detail);
      })
      .catch((err) => {
        if (gen !== sessionGenRef.current) return;
        const msg = err instanceof Error ? err.message : "Failed to load run";
        if (msg.startsWith("401 ") || msg.startsWith("403 ")) {
          handleLogout();
        }
        setErrorBanner(msg);
      });

    setLiveEvents([]);
    const unsub = subscribeRunEvents(
      selectedRunId,
      (ev) => {
        if (gen !== sessionGenRef.current) return;
        setLiveEvents((prev) => {
          const exists = prev.some((p) => p.timestamp === ev.timestamp && p.event_type === ev.event_type);
          return exists ? prev : [...prev, ev];
        });
        void getRunDetail(selectedRunId).then((d) => {
          if (gen === sessionGenRef.current) setSelectedRun(d);
        }).catch(() => {});
        void getOverview().then((o) => {
          if (gen === sessionGenRef.current) setOverview(o);
        }).catch(() => {});
      },
      setSseStatus,
      operatorToken,
      handleLogout
    );
    return unsub;
  }, [operatorToken, selectedRunId, handleLogout]);

  const handleToggleKillSwitch = async () => {
    if (!overview) return;
    try {
      await setKillSwitch(!overview.kill_switch_active, operatorToken);
      await refreshAll();
      if (selectedRunId) {
        setSelectedRun(await getRunDetail(selectedRunId));
      }
      setErrorBanner(null);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Kill switch request failed");
    }
  };

  const handleCancelRun = async (runId: string) => {
    const gen = sessionGenRef.current;
    try {
      await cancelRun(runId, operatorToken);
      if (sessionGenRef.current !== gen) return;
      await refreshAll();
      if (sessionGenRef.current !== gen) return;
      const detail = await getRunDetail(runId);
      if (sessionGenRef.current !== gen) return;
      setSelectedRun(detail);
      setErrorBanner(null);
    } catch (err) {
      if (sessionGenRef.current !== gen) return;
      setErrorBanner(err instanceof Error ? err.message : "Cancel run failed");
    }
  };

  const currentTool = useMemo(() => {
    if (!selectedRun) return "—";
    const toolEvents = selectedRun.audit_events.filter((e) => e.tool_name);
    return toolEvents.length > 0 ? toolEvents[toolEvents.length - 1].tool_name || "—" : "—";
  }, [selectedRun]);

  const latestRationale = useMemo(() => {
    if (!selectedRun) return "—";
    const t = selectedRun.transitions;
    return t.length > 0 ? t[t.length - 1].rationale : "Awaiting first state transition";
  }, [selectedRun]);

  const remediationData = useMemo(() => {
    if (!selectedRun) return null;
    let baselineExit: number | null = null;
    let verifyExit: number | null = null;
    let patchDiff: string | null = null;
    let changedFiles: string[] = [];

    for (const ev of selectedRun.audit_events) {
      if (ev.tool_name === "fetch_pr_context" && ev.sanitized_result_json) {
        try {
          const res = JSON.parse(ev.sanitized_result_json) as { changed_files?: string[] };
          if (res.changed_files) changedFiles = res.changed_files;
        } catch {
          // ignore
        }
      }
      if (ev.tool_name === "propose_patch" && ev.sanitized_result_json) {
        try {
          const res = JSON.parse(ev.sanitized_result_json) as { patch_diff?: string };
          if (res.patch_diff) patchDiff = res.patch_diff;
        } catch {
          // ignore
        }
      }
      if (ev.tool_name === "run_sandbox_tests" && ev.sanitized_result_json) {
        try {
          const res = JSON.parse(ev.sanitized_result_json) as { exit_code?: number };
          if (ev.state === "EXECUTING_TESTS" && typeof res.exit_code === "number") baselineExit = res.exit_code;
          if (ev.state === "VERIFYING" && typeof res.exit_code === "number") verifyExit = res.exit_code;
        } catch {
          // ignore
        }
      }
    }
    return { baselineExit, verifyExit, patchDiff, changedFiles };
  }, [selectedRun]);

  const filteredAudit = useMemo(() => {
    if (!selectedRun) return [];
    const q = auditSearch.trim().toLowerCase();
    if (!q) return selectedRun.audit_events;
    return selectedRun.audit_events.filter(
      (e) =>
        e.action.toLowerCase().includes(q) ||
        (e.tool_name || "").toLowerCase().includes(q) ||
        (e.policy_decision || "").toLowerCase().includes(q) ||
        e.rationale.toLowerCase().includes(q) ||
        (e.error || "").toLowerCase().includes(q)
    );
  }, [selectedRun, auditSearch]);

  const estimatedCostLabel = useMemo(() => {
    if (!selectedRun || selectedRun.model_tokens <= 0) return "Unavailable (0 tokens recorded)";
    // Clearly labeled estimate only; exact billing depends on provider tier
    const estUsd = (selectedRun.model_tokens / 1_000_000) * 0.15;
    return `~$${estUsd.toFixed(6)} est. (${selectedRun.model_tokens.toLocaleString()} tokens)`;
  }, [selectedRun]);

  return (
    <div className="min-h-screen bg-[#090d16] text-slate-100">
      {/* Top Bar */}
      <header className="border-b border-slate-800/80 bg-[#0d1321] px-6 py-4">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-cyan-500/40 bg-cyan-500/10 text-cyan-400">
              <Shield className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-slate-100">BuildSentry</h1>
              <p className="text-xs text-slate-400">Detect. Diagnose. Repair. Verify. Autonomous PR Remediation</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {!operatorToken ? (
              <div className="flex items-center gap-2 rounded-md border border-slate-700 bg-slate-900/90 px-2.5 py-1.5 text-xs">
                <Lock className="h-3.5 w-3.5 text-cyan-400" />
                <input
                  type="password"
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleLogin();
                  }}
                  placeholder="Operator Token"
                  aria-label="Operator Token"
                  className="w-44 bg-transparent text-slate-200 placeholder-slate-500 focus:outline-none"
                />
                <button
                  onClick={handleLogin}
                  className="rounded bg-cyan-600/80 px-2 py-0.5 text-xs font-medium text-white hover:bg-cyan-500"
                >
                  Sign In
                </button>
              </div>
            ) : (
              <button
                onClick={handleLogout}
                className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900/90 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-amber-500/50 hover:text-amber-300"
              >
                <Lock className="h-3.5 w-3.5 text-emerald-400" />
                Logout
              </button>
            )}

            <button
              onClick={() => void refreshAll()}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-cyan-500/50 hover:text-cyan-300"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>

            <button
              onClick={() => void handleToggleKillSwitch()}
              className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-semibold transition ${
                overview?.kill_switch_active
                  ? "border-red-500 bg-red-600/25 text-red-200 hover:bg-red-600/40"
                  : "border-red-500/50 bg-red-500/10 text-red-300 hover:bg-red-500/20"
              }`}
            >
              <OctagonAlert className="h-3.5 w-3.5" />
              {overview?.kill_switch_active ? "EMERGENCY STOP ACTIVE (RESET)" : "GLOBAL KILL SWITCH"}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 p-6">
        {errorBanner && (
          <div className="flex items-center gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            <AlertTriangle className="h-4 w-4 shrink-0 text-red-400" />
            <span>{errorBanner}</span>
          </div>
        )}

        {/* 1. Agent Overview */}
        <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-4">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Availability</p>
            <div className="mt-2 flex items-center gap-2">
              {overview?.agent_available ? (
                <CheckCircle2 className="h-5 w-5 text-emerald-400" />
              ) : (
                <XCircle className="h-5 w-5 text-red-400" />
              )}
              <span className="text-lg font-semibold">
                {overview ? (overview.agent_available ? "Operational" : "Halted") : "—"}
              </span>
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-4">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Active Runs</p>
            <p className="mt-2 text-2xl font-semibold text-cyan-400">{overview?.active_runs ?? "—"}</p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-4">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Completed</p>
            <p className="mt-2 text-2xl font-semibold text-emerald-400">{overview?.completed_runs ?? "—"}</p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-4">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Failed / Escalated</p>
            <p className="mt-2 text-2xl font-semibold text-amber-400">
              {overview?.failed_and_escalated_runs ?? "—"}
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-4">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-400">Authorized Repos</p>
            <p className="mt-2 truncate text-sm font-medium text-slate-200">
              {overview && overview.allowed_repos.length > 0
                ? overview.allowed_repos.join(", ")
                : "None (Fail-Closed)"}
            </p>
          </div>
        </section>

        {/* Main 2-column grid */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* Left: Run Selector + Live Execution Monitor */}
          <div className="space-y-6 lg:col-span-7">
            {/* 2. Live Execution Monitor */}
            <section className="rounded-xl border border-slate-800 bg-[#0f172a] p-5">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Activity className="h-4 w-4 text-cyan-400" />
                  <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
                    Live Execution Monitor
                  </h2>
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <span
                    className={`rounded-full border px-2 py-0.5 ${
                      selectedRun && TERMINAL_STATES.has(selectedRun.state)
                        ? "border-slate-700 bg-slate-800 text-slate-300"
                        : sseStatus === "connected"
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                        : sseStatus === "reconnecting"
                        ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                        : "border-slate-700 bg-slate-800 text-slate-400"
                    }`}
                  >
                    SSE: {selectedRun && TERMINAL_STATES.has(selectedRun.state) ? "terminal" : sseStatus}
                  </span>
                  {selectedRun && !TERMINAL_STATES.has(selectedRun.state) && (
                    <button
                      onClick={() => void handleCancelRun(selectedRun.run_id)}
                      className="rounded border border-red-500/40 bg-red-500/15 px-2.5 py-0.5 font-medium text-red-300 hover:bg-red-500/25"
                    >
                      Cancel Run
                    </button>
                  )}
                </div>
              </div>

              {selectedRun ? (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 gap-3 rounded-lg border border-slate-800 bg-[#0b1120] p-3 text-xs sm:grid-cols-4">
                    <div>
                      <span className="text-slate-400">State</span>
                      <div className="mt-1">
                        <span className={`inline-block rounded border px-2 py-0.5 font-medium ${stateBadgeClass(selectedRun.state)}`}>
                          {selectedRun.state}
                        </span>
                      </div>
                    </div>
                    <div>
                      <span className="text-slate-400">Current Tool</span>
                      <p className="mt-1 font-mono text-cyan-300">{currentTool}</p>
                    </div>
                    <div>
                      <span className="text-slate-400">Elapsed</span>
                      <p className="mt-1 font-mono text-slate-200">
                        {formatElapsed(selectedRun.created_at, selectedRun.completed_at, nowMs)}
                      </p>
                    </div>
                    <div>
                      <span className="text-slate-400">Model Usage</span>
                      <p className="mt-1 font-mono text-slate-200">{selectedRun.model_calls} calls</p>
                      <p className="text-[11px] text-slate-400">{estimatedCostLabel}</p>
                    </div>
                  </div>

                  <div className="rounded-lg border border-slate-800 bg-[#0b1120] p-3 text-xs">
                    <span className="text-slate-400">Latest Decision Rationale: </span>
                    <span className="text-slate-200">{latestRationale}</span>
                  </div>

                  <div className="max-h-56 space-y-1.5 overflow-y-auto rounded-lg border border-slate-800 bg-[#090d16] p-3 font-mono text-xs">
                    {liveEvents.length === 0 ? (
                      <p className="text-slate-500">No SSE trace events recorded yet for this run.</p>
                    ) : (
                      liveEvents.map((ev, idx) => (
                        <div key={`${ev.timestamp}-${idx}`} className="flex gap-2 border-b border-slate-800/50 pb-1">
                          <span className="shrink-0 text-slate-500">{ev.timestamp.slice(11, 19)}</span>
                          <span className="shrink-0 text-cyan-400">[{ev.event_type}]</span>
                          <span className="truncate text-slate-300">{JSON.stringify(ev.payload)}</span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              ) : (
                <p className="text-sm text-slate-400">Select a run from the Audit Trail or trigger a PR event.</p>
              )}
            </section>

            {/* 3. Pull Request Intelligence & 4. Remediation Center */}
            <section className="grid grid-cols-1 gap-6 md:grid-cols-2">
              <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-5">
                <div className="mb-3 flex items-center gap-2">
                  <GitPullRequest className="h-4 w-4 text-cyan-400" />
                  <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
                    Pull Request Intelligence
                  </h2>
                </div>
                {selectedRun ? (
                  <dl className="space-y-2 text-xs">
                    <div className="flex justify-between">
                      <dt className="text-slate-400">Repository</dt>
                      <dd className="font-mono text-slate-200">{selectedRun.repo}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-400">PR / Head SHA</dt>
                      <dd className="font-mono text-cyan-300">
                        #{selectedRun.pr_number} @ {selectedRun.head_sha.slice(0, 7)}
                      </dd>
                    </div>
                    <div className="flex justify-between">
                      <dt className="text-slate-400">Branches</dt>
                      <dd className="font-mono text-slate-300">
                        {selectedRun.head_branch} → {selectedRun.base_branch}
                      </dd>
                    </div>
                    <div className="pt-2">
                      <dt className="text-slate-400">Summary / Error</dt>
                      <dd className="mt-1 rounded bg-[#0b1120] p-2 text-slate-200">
                        {selectedRun.final_summary || selectedRun.error_message || "Pending completion"}
                      </dd>
                    </div>
                  </dl>
                ) : (
                  <p className="text-xs text-slate-500">No run selected.</p>
                )}
              </div>

              <div className="rounded-xl border border-slate-800 bg-[#0f172a] p-5">
                <div className="mb-3 flex items-center gap-2">
                  <FileCode2 className="h-4 w-4 text-cyan-400" />
                  <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
                    Remediation Center
                  </h2>
                </div>
                {remediationData ? (
                  <div className="space-y-2 text-xs">
                    <div className="flex justify-between">
                      <span className="text-slate-400">Baseline Sandbox Exit</span>
                      <span className="font-mono text-slate-200">
                        {remediationData.baselineExit !== null ? remediationData.baselineExit : "—"}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Verified Patch Exit</span>
                      <span className="font-mono text-emerald-300">
                        {remediationData.verifyExit !== null ? remediationData.verifyExit : "—"}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Changed Files</span>
                      <span className="font-mono text-slate-300">
                        {remediationData.changedFiles.length > 0 ? remediationData.changedFiles.join(", ") : "—"}
                      </span>
                    </div>
                    {remediationData.patchDiff ? (
                      <pre className="max-h-36 overflow-auto rounded bg-[#090d16] p-2 font-mono text-[11px] text-emerald-300">
                        {remediationData.patchDiff}
                      </pre>
                    ) : (
                      <p className="text-slate-500">No candidate patch generated for this run.</p>
                    )}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">No run selected.</p>
                )}
              </div>
            </section>
          </div>

          {/* Right: 5. Safety Center */}
          <div className="space-y-6 lg:col-span-5">
            <section className="rounded-xl border border-slate-800 bg-[#0f172a] p-5">
              <div className="mb-4 flex items-center gap-2">
                <Shield className="h-4 w-4 text-cyan-400" />
                <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">Safety Center</h2>
              </div>
              {safety ? (
                <div className="space-y-4 text-xs">
                  <div className="grid grid-cols-2 gap-2">
                    <div className="rounded-lg border border-slate-800 bg-[#0b1120] p-2.5">
                      <span className="text-slate-400">Sandbox Network</span>
                      <p className="mt-1 font-semibold text-emerald-400">
                        {safety.sandbox_network_disabled ? "Disabled (--network=none)" : "Enabled"}
                      </p>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-[#0b1120] p-2.5">
                      <span className="text-slate-400">GitHub Writes</span>
                      <p className="mt-1 font-semibold text-amber-300">
                        {safety.allow_github_write_actions ? "Enabled (Allowlisted)" : "Blocked (Read-Only)"}
                      </p>
                    </div>
                  </div>

                  <div>
                    <p className="mb-1 text-slate-400">Protected Branches</p>
                    <div className="flex flex-wrap gap-1.5">
                      {safety.protected_branches.map((b) => (
                        <span key={b} className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-slate-300">
                          {b}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div>
                    <p className="mb-1 text-slate-400">Blocked Destructive Operations</p>
                    <div className="flex flex-wrap gap-1.5">
                      {safety.blocked_operations.map((op) => (
                        <span key={op} className="rounded border border-red-500/30 bg-red-500/10 px-2 py-0.5 font-mono text-red-300">
                          {op}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-lg border border-slate-800 bg-[#0b1120] p-3">
                    <p className="mb-2 font-semibold text-slate-300">Execution Budgets</p>
                    <div className="grid grid-cols-2 gap-y-1 text-slate-400">
                      <span>Max Steps: {safety.budgets.max_agent_steps}</span>
                      <span>Max Patch Retries: {safety.budgets.max_patch_retries}</span>
                      <span>Max Duration: {safety.budgets.max_run_duration_seconds}s</span>
                      <span>Max Model Calls: {safety.budgets.max_model_calls}</span>
                      <span>Max Patch Files: {safety.budgets.max_patch_files}</span>
                      <span>Max Patch Lines: {safety.budgets.max_patch_lines}</span>
                    </div>
                  </div>
                </div>
              ) : (
                <p className="text-xs text-slate-500">Loading safety policies…</p>
              )}
            </section>
          </div>
        </div>

        {/* 6. Audit Trail */}
        <section className="rounded-xl border border-slate-800 bg-[#0f172a] p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Terminal className="h-4 w-4 text-cyan-400" />
              <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">Audit Trail &amp; Run History</h2>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs">
                <Search className="h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  value={auditSearch}
                  onChange={(e) => setAuditSearch(e.target.value)}
                  placeholder="Filter audit events…"
                  className="bg-transparent text-slate-200 placeholder-slate-500 focus:outline-none"
                />
              </div>
              {selectedRun && (
                <a
                  href={`/api/runs/${encodeURIComponent(selectedRun.run_id)}/trace/export`}
                  className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/10 px-3 py-1 text-xs font-medium text-cyan-300 hover:bg-cyan-500/20"
                >
                  <Download className="h-3.5 w-3.5" />
                  Export Sanitized JSONL
                </a>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-800 bg-[#0b1120] lg:col-span-4">
              {runs.length === 0 ? (
                <p className="p-3 text-xs text-slate-500">No runs recorded yet.</p>
              ) : (
                runs.map((r) => (
                  <button
                    key={r.run_id}
                    onClick={() => setSelectedRunId(r.run_id)}
                    className={`flex w-full items-center justify-between border-b border-slate-800/70 px-3 py-2.5 text-left text-xs transition hover:bg-slate-800/50 ${
                      selectedRunId === r.run_id ? "bg-cyan-500/10" : ""
                    }`}
                  >
                    <div className="min-w-0">
                      <p className="truncate font-mono text-slate-200">
                        {r.repo}#{r.pr_number}
                      </p>
                      <p className="truncate font-mono text-[11px] text-slate-500">{r.run_id.slice(0, 8)}</p>
                    </div>
                    <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium ${stateBadgeClass(r.state)}`}>
                      {r.state}
                    </span>
                  </button>
                ))
              )}
            </div>

            <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-800 bg-[#0b1120] lg:col-span-8">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-slate-900 text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Time</th>
                    <th className="px-3 py-2">Action / Tool</th>
                    <th className="px-3 py-2">Policy</th>
                    <th className="px-3 py-2">Rationale / Error</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {filteredAudit.length === 0 ? (
                    <tr>
                      <td colSpan={4} className="px-3 py-4 text-center text-slate-500">
                        No audit events match filter.
                      </td>
                    </tr>
                  ) : (
                    filteredAudit.map((ev) => (
                      <tr key={ev.id} className="hover:bg-slate-800/30">
                        <td className="whitespace-nowrap px-3 py-2 font-mono text-slate-500">
                          {ev.timestamp.slice(11, 19)}
                        </td>
                        <td className="px-3 py-2 font-mono text-cyan-300">
                          {ev.tool_name || ev.action}
                        </td>
                        <td className="px-3 py-2">
                          {ev.policy_decision ? (
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                ev.policy_decision === "ALLOW"
                                  ? "bg-emerald-500/15 text-emerald-300"
                                  : "bg-red-500/15 text-red-300"
                              }`}
                            >
                              {ev.policy_decision}
                            </span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="px-3 py-2 text-slate-300">
                          {ev.error ? <span className="text-red-300">{ev.error}</span> : ev.rationale}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
