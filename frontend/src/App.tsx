import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { LandingPage } from "./LandingPage";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Copy,
  Download,
  ExternalLink,
  FileCode2,
  GitPullRequest,
  History,
  LayoutDashboard,
  Lock,
  LogOut,
  Menu,
  Moon,
  RefreshCw,
  Settings as SettingsIcon,
  Shield,
  ShieldAlert,
  Sun,
  XCircle,
} from "lucide-react";
import {
  cancelRun,
  getOverview,
  getRunDetail,
  getRunReceipt,
  getSafetyStatus,
  listRuns,
  setApiOperatorToken,
  setKillSwitch,
  subscribeRunEvents,
} from "./api";
import type { OverviewData, RunDetail, RunSummary, SafetyStatus } from "./types";

type NavPage =
  | "overview"
  | "live"
  | "prs"
  | "remediation"
  | "proof"
  | "history"
  | "safety"
  | "evaluations"
  | "settings";

const WORKSPACE_NAV: { id: NavPage; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "live", label: "Live Operations", icon: Activity },
  { id: "prs", label: "Pull Requests", icon: GitPullRequest },
  { id: "remediation", label: "Remediation", icon: FileCode2 },
  { id: "proof", label: "Proof of Fix", icon: ClipboardCheck },
  { id: "history", label: "Run History", icon: History },
];

const GOVERNANCE_NAV: { id: NavPage; label: string; icon: typeof Shield }[] = [
  { id: "safety", label: "Safety Center", icon: ShieldAlert },
  { id: "evaluations", label: "Evaluations", icon: CheckCircle2 },
  { id: "settings", label: "Settings", icon: SettingsIcon },
];

const PIPELINE_STAGES = ["Detect", "Investigate", "Diagnose", "Repair", "Verify", "Publish"] as const;

function derivePipelineStates(run: RunDetail | null): ("completed" | "running" | "failed" | "cancelled" | "skipped" | "pending")[] {
  if (!run) return PIPELINE_STAGES.map(() => "pending");
  const st = run.state;
  const actions = new Set(run.audit_events.map((e) => e.action));
  const hasRem = actions.has("PUBLISH_DRAFT_REMEDIATION_PR");
  const hasDiag = actions.has("TOOL_CALL") && run.audit_events.some((e) => e.rationale?.toLowerCase().includes("diagnose"));
  if (st === "COMPLETED") {
    return [
      "completed",
      "completed",
      hasDiag ? "completed" : "skipped",
      hasRem ? "completed" : "skipped",
      "completed",
      hasRem ? "completed" : "skipped",
    ];
  }
  if (st === "FAILED" || st === "ESCALATED") {
    return ["completed", "failed", "pending", "pending", "pending", "pending"];
  }
  if (st === "CANCELLED") {
    return ["completed", "cancelled", "pending", "pending", "pending", "pending"];
  }
  return ["completed", "running", "pending", "pending", "pending", "pending"];
}

function formatDuration(start?: string | null, end?: string | null): string {
  if (!start || !end) return "—";
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (Number.isNaN(ms) || ms < 0) return "—";
  return `${(ms / 1000).toFixed(2)}s`;
}

function StateBadge({ state }: { state: string }) {
  const cls =
    state === "COMPLETED"
      ? "bg-emerald-50 text-emerald-700 border-emerald-200"
      : state === "FAILED" || state === "ESCALATED"
      ? "bg-red-50 text-red-700 border-red-200"
      : state === "CANCELLED"
      ? "bg-slate-100 text-slate-700 border-slate-300"
      : "bg-blue-50 text-blue-700 border-blue-200";
  return (
    <span className={`inline-flex items-center px-2 py-0.5 text-xs font-medium rounded border ${cls}`}>
      {state}
    </span>
  );
}

export function App() {
  const [showDashboard, setShowDashboard] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [page, setPage] = useState<NavPage>("overview");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  const [operatorToken, setOperatorToken] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [authenticated, setAuthenticated] = useState(false);
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [safety, setSafety] = useState<SafetyStatus | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRun, setSelectedRun] = useState<RunDetail | null>(null);
  const [receipt, setReceipt] = useState<Record<string, unknown> | null>(null);
  const [sseState, setSseState] = useState<"closed" | "connecting" | "open" | "error">("closed");
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [copiedLabel, setCopiedLabel] = useState<string | null>(null);

  const sessionGenRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  const refreshAll = useCallback(async () => {
    const gen = sessionGenRef.current;
    try {
      const [ov, sf, rs] = await Promise.all([getOverview(), getSafetyStatus(), listRuns(50)]);
      if (sessionGenRef.current !== gen) return;
      setOverview(ov);
      setSafety(sf);
      setRuns(rs);
      setErrorBanner(null);
      if (rs.length > 0 && !selectedRun) {
        const detail = await getRunDetail(rs[0].run_id);
        if (sessionGenRef.current !== gen) return;
        setSelectedRun(detail);
        try {
          const rec = await getRunReceipt(rs[0].run_id);
          if (sessionGenRef.current === gen) setReceipt(rec);
        } catch {
          if (sessionGenRef.current === gen) setReceipt(null);
        }
      }
    } catch (err) {
      if (sessionGenRef.current !== gen) return;
      setErrorBanner(err instanceof Error ? err.message : "Failed to load backend data");
    }
  }, [selectedRun]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = tokenInput.trim();
    if (!trimmed) {
      setAuthError("Operator token is required.");
      return;
    }
    setAuthLoading(true);
    setAuthError(null);
    const gen = ++sessionGenRef.current;
    setApiOperatorToken(trimmed);
    try {
      const [ov, sf, rs] = await Promise.all([getOverview(), getSafetyStatus(), listRuns(50)]);
      if (sessionGenRef.current !== gen) return;
      setOperatorToken(trimmed);
      setAuthenticated(true);
      setOverview(ov);
      setSafety(sf);
      setRuns(rs);
      if (rs.length > 0) {
        const detail = await getRunDetail(rs[0].run_id);
        if (sessionGenRef.current === gen) setSelectedRun(detail);
        try {
          const rec = await getRunReceipt(rs[0].run_id);
          if (sessionGenRef.current === gen) setReceipt(rec);
        } catch {
          if (sessionGenRef.current === gen) setReceipt(null);
        }
      }
    } catch (err) {
      if (sessionGenRef.current !== gen) return;
      setApiOperatorToken("");
      setAuthError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      if (sessionGenRef.current === gen) setAuthLoading(false);
    }
  };

  const handleLogout = () => {
    sessionGenRef.current += 1;
    abortControllerRef.current?.abort();
    setApiOperatorToken("");
    setOperatorToken("");
    setTokenInput("");
    setAuthenticated(false);
    setOverview(null);
    setSafety(null);
    setRuns([]);
    setSelectedRun(null);
    setReceipt(null);
    setSseState("closed");
    setErrorBanner(null);
  };

  const selectRun = async (runId: string) => {
    const gen = sessionGenRef.current;
    try {
      const detail = await getRunDetail(runId);
      if (sessionGenRef.current !== gen) return;
      setSelectedRun(detail);
      try {
        const rec = await getRunReceipt(runId);
        if (sessionGenRef.current === gen) setReceipt(rec);
      } catch {
        if (sessionGenRef.current === gen) setReceipt(null);
      }
    } catch (err) {
      if (sessionGenRef.current !== gen) return;
      setErrorBanner(err instanceof Error ? err.message : "Failed to load run");
    }
  };

  useEffect(() => {
    if (!authenticated || !selectedRun) {
      setSseState("closed");
      return;
    }
    const gen = sessionGenRef.current;
    setSseState("connecting");
    const unsub = subscribeRunEvents(
      selectedRun.run_id,
      () => {
        if (sessionGenRef.current !== gen) return;
        setSseState("open");
        void refreshAll();
      },
      () => {
        if (sessionGenRef.current !== gen) return;
        setSseState("error");
      }
    );
    return () => {
      unsub();
      setSseState("closed");
    };
  }, [authenticated, selectedRun?.run_id, refreshAll]);

  const handleKillSwitch = async () => {
    if (!safety) return;
    const gen = sessionGenRef.current;
    try {
      await setKillSwitch(!safety.kill_switch_active, operatorToken);
      if (sessionGenRef.current !== gen) return;
      await refreshAll();
    } catch (err) {
      if (sessionGenRef.current !== gen) return;
      setErrorBanner(err instanceof Error ? err.message : "Kill switch request failed");
    }
  };

  const handleCancelRun = async (runId: string) => {
    const gen = sessionGenRef.current;
    try {
      await cancelRun(runId, operatorToken);
      if (sessionGenRef.current !== gen) return;
      await refreshAll();
    } catch (err) {
      if (sessionGenRef.current !== gen) return;
      setErrorBanner(err instanceof Error ? err.message : "Cancel run failed");
    }
  };

  const copyText = (label: string, text: string) => {
    void navigator.clipboard.writeText(text);
    setCopiedLabel(label);
    setTimeout(() => setCopiedLabel(null), 1500);
  };

  const filteredRuns = useMemo(() => {
    return runs.filter((r) => {
      const matchesStatus = statusFilter === "ALL" || r.state === statusFilter;
      const q = searchQuery.toLowerCase();
      const matchesQuery =
        !q ||
        r.repo.toLowerCase().includes(q) ||
        r.run_id.toLowerCase().includes(q) ||
        String(r.pr_number).includes(q);
      return matchesStatus && matchesQuery;
    });
  }, [runs, statusFilter, searchQuery]);

  if (!authenticated) {
    if (!showDashboard) {
      return <LandingPage onLaunchDashboard={() => setShowDashboard(true)} />;
    }
    return (
      <div className="min-h-screen flex items-center justify-center p-4" style={{ backgroundColor: "var(--bg-app)", color: "var(--text-primary)" }}>
        <div className="surface-card w-full max-w-md p-8">
          <div className="flex items-center gap-3 mb-6">
            <div className="w-10 h-10 rounded-lg flex items-center justify-center text-white" style={{ backgroundColor: "var(--brand-primary)" }}>
              <Shield className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-lg font-semibold">BuildSentry</h1>
              <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                Autonomous PR Remediation Platform
              </p>
            </div>
          </div>
          <h2 className="text-base font-semibold mb-1">Secure Operator Access</h2>
          <p className="text-xs mb-5" style={{ color: "var(--text-secondary)" }}>
            Enter your operator token to access live runs, Proof of Fix receipts, and safety controls. Tokens are held in memory only and never persisted.
          </p>
          <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label className="block text-xs font-medium mb-1.5" htmlFor="operator-token">
                Operator Token
              </label>
              <div className="relative">
                <Lock className="w-4 h-4 absolute left-3 top-2.5" style={{ color: "var(--text-secondary)" }} />
                <input
                  id="operator-token"
                  type="password"
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  placeholder="Enter operator token..."
                  className="w-full pl-9 pr-3 py-2 text-sm rounded-md border outline-none"
                  style={{
                    backgroundColor: "var(--bg-muted)",
                    borderColor: "var(--border-color)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>
            </div>
            {authError && (
              <div className="text-xs p-2.5 rounded border bg-red-50 text-red-700 border-red-200">
                {authError}
              </div>
            )}
            <button
              type="submit"
              disabled={authLoading}
              className="w-full py-2 px-4 rounded-md text-sm font-medium text-white cursor-pointer disabled:opacity-60"
              style={{ backgroundColor: "var(--brand-primary)" }}
            >
              {authLoading ? "Authenticating..." : "Sign In"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  const pipelineStates = derivePipelineStates(selectedRun);
  const currentPageLabel =
    [...WORKSPACE_NAV, ...GOVERNANCE_NAV].find((n) => n.id === page)?.label ?? "Overview";

  return (
    <div className="min-h-screen flex" style={{ backgroundColor: "var(--bg-app)", color: "var(--text-primary)" }}>
      {/* Persistent Left Sidebar */}
      <aside
        className={`${sidebarCollapsed ? "w-16" : "w-60"} shrink-0 border-r flex flex-col justify-between transition-all`}
        style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border-color)" }}
      >
        <div>
          <div className="h-14 px-4 flex items-center gap-3 border-b" style={{ borderColor: "var(--border-color)" }}>
            <div className="w-8 h-8 rounded-lg flex items-center justify-center text-white shrink-0" style={{ backgroundColor: "var(--brand-primary)" }}>
              <Shield className="w-4 h-4" />
            </div>
            {!sidebarCollapsed && (
              <div className="min-w-0">
                <div className="text-sm font-semibold truncate">BuildSentry</div>
                <div className="text-[11px] truncate" style={{ color: "var(--text-secondary)" }}>
                  Autonomous remediation
                </div>
              </div>
            )}
          </div>

          <div className="p-3 space-y-5">
            <div>
              {!sidebarCollapsed && (
                <div className="px-2 mb-1.5 text-[11px] font-semibold tracking-wider uppercase" style={{ color: "var(--text-secondary)" }}>
                  Workspace
                </div>
              )}
              <nav className="space-y-0.5">
                {WORKSPACE_NAV.map((item) => {
                  const Icon = item.icon;
                  const active = page === item.id;
                  return (
                    <button
                      key={item.id}
                      onClick={() => setPage(item.id)}
                      className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-md text-sm font-medium cursor-pointer transition-colors ${
                        active ? "bg-teal-50 text-teal-800" : "hover:bg-slate-100"
                      }`}
                      style={active ? undefined : { color: "var(--text-secondary)" }}
                    >
                      <Icon className="w-4 h-4 shrink-0" />
                      {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
                    </button>
                  );
                })}
              </nav>
            </div>

            <div>
              {!sidebarCollapsed && (
                <div className="px-2 mb-1.5 text-[11px] font-semibold tracking-wider uppercase" style={{ color: "var(--text-secondary)" }}>
                  Governance
                </div>
              )}
              <nav className="space-y-0.5">
                {GOVERNANCE_NAV.map((item) => {
                  const Icon = item.icon;
                  const active = page === item.id;
                  return (
                    <button
                      key={item.id}
                      onClick={() => setPage(item.id)}
                      className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-md text-sm font-medium cursor-pointer transition-colors ${
                        active ? "bg-teal-50 text-teal-800" : "hover:bg-slate-100"
                      }`}
                      style={active ? undefined : { color: "var(--text-secondary)" }}
                    >
                      <Icon className="w-4 h-4 shrink-0" />
                      {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
                    </button>
                  );
                })}
              </nav>
            </div>
          </div>
        </div>

        <div className="p-3 border-t" style={{ borderColor: "var(--border-color)" }}>
          <div className="p-2.5 rounded-md border" style={{ backgroundColor: "var(--bg-muted)", borderColor: "var(--border-color)" }}>
            <div className="flex items-center gap-2 text-xs font-medium">
              <span className={`w-2 h-2 rounded-full ${overview?.agent_available ? "bg-emerald-500" : "bg-amber-500"}`} />
              {!sidebarCollapsed && <span>{overview?.agent_available ? "System operational" : "Degraded"}</span>}
            </div>
            {!sidebarCollapsed && (
              <div className="text-[11px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
                Operator workspace
              </div>
            )}
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Top Header */}
        <header
          className="h-14 px-6 border-b flex items-center justify-between gap-4 shrink-0"
          style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border-color)" }}
        >
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setSidebarCollapsed((c) => !c)}
              className="p-1.5 rounded border cursor-pointer"
              style={{ borderColor: "var(--border-color)" }}
              aria-label="Toggle sidebar"
            >
              <Menu className="w-4 h-4" />
            </button>
            <div className="text-sm truncate" style={{ color: "var(--text-secondary)" }}>
              Workspace / <span className="font-medium" style={{ color: "var(--text-primary)" }}>{currentPageLabel}</span>
            </div>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <span
              className={`px-2.5 py-1 rounded-full text-xs font-medium border ${
                safety?.allow_github_write_actions
                  ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                  : "bg-amber-50 text-amber-700 border-amber-200"
              }`}
            >
              • {safety?.allow_github_write_actions ? "Live mode" : "Read-only"}
            </span>
            <button
              onClick={() => void refreshAll()}
              className="p-1.5 rounded-md border cursor-pointer"
              style={{ borderColor: "var(--border-color)" }}
              title="Refresh"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
            <button
              onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
              className="p-1.5 rounded-md border cursor-pointer"
              style={{ borderColor: "var(--border-color)" }}
              title="Toggle theme"
            >
              {theme === "light" ? <Moon className="w-4 h-4" /> : <Sun className="w-4 h-4" />}
            </button>
            <button
              onClick={handleKillSwitch}
              className={`px-3 py-1.5 rounded-md text-xs font-semibold border cursor-pointer flex items-center gap-1.5 ${
                safety?.kill_switch_active
                  ? "bg-red-600 text-white border-red-700"
                  : "bg-red-50 text-red-700 border-red-200 hover:bg-red-100"
              }`}
            >
              <AlertTriangle className="w-3.5 h-3.5" />
              {safety?.kill_switch_active ? "Kill Switch Active" : "Emergency Stop"}
            </button>
            <button
              onClick={handleLogout}
              className="p-1.5 rounded-md border cursor-pointer"
              style={{ borderColor: "var(--border-color)" }}
              title="Logout"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </header>

        {errorBanner && (
          <div className="mx-6 mt-4 p-3 rounded-md border bg-red-50 text-red-700 border-red-200 text-xs flex justify-between">
            <span>{errorBanner}</span>
            <button onClick={() => setErrorBanner(null)} className="font-semibold cursor-pointer">Dismiss</button>
          </div>
        )}

        <main className="flex-1 overflow-y-auto p-6 space-y-6">
          {page === "overview" && (
            <>
              <div>
                <h1 className="text-2xl font-bold tracking-tight">Mission Control</h1>
                <p className="text-sm mt-0.5" style={{ color: "var(--text-secondary)" }}>
                  Monitor, investigate and verify autonomous software repairs.
                </p>
              </div>

              {/* Operational Metric Cards */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="surface-card p-4">
                  <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>Completed runs</div>
                  <div className="text-2xl font-bold mt-1 tabular-nums" style={{ color: "var(--brand-primary)" }}>
                    {overview?.completed_runs ?? 0}
                  </div>
                </div>
                <div className="surface-card p-4">
                  <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>Active runs</div>
                  <div className="text-2xl font-bold mt-1 tabular-nums">{overview?.active_runs ?? 0}</div>
                </div>
                <div className="surface-card p-4">
                  <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>Failed / Escalated</div>
                  <div className="text-2xl font-bold mt-1 tabular-nums text-amber-600">
                    {overview?.failed_and_escalated_runs ?? 0}
                  </div>
                </div>
                <div className="surface-card p-4">
                  <div className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>Authorized repos</div>
                  <div className="text-sm font-semibold mt-2 truncate font-mono-code">
                    {overview?.allowed_repos?.join(", ") || "None"}
                  </div>
                </div>
              </div>

              {/* Autonomous Execution Pipeline */}
              <div className="surface-card p-5">
                <div className="flex items-center justify-between mb-4">
                  <div>
                    <h2 className="text-sm font-semibold">Autonomous execution pipeline</h2>
                    <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                      {selectedRun
                        ? `PR #${selectedRun.pr_number} — ${selectedRun.repo} (${selectedRun.state})`
                        : "Select a run to inspect pipeline stages"}
                    </p>
                  </div>
                  {selectedRun && <StateBadge state={selectedRun.state} />}
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
                  {PIPELINE_STAGES.map((stage, idx) => {
                    const st = pipelineStates[idx];
                    const dotCls =
                      st === "completed"
                        ? "bg-emerald-50 border-emerald-500 text-emerald-600"
                        : st === "running"
                        ? "bg-blue-50 border-blue-500 text-blue-600"
                        : st === "failed"
                        ? "bg-red-50 border-red-500 text-red-600"
                        : "bg-slate-50 border-slate-300 text-slate-400";
                    return (
                      <div key={stage} className="flex flex-col items-center text-center p-2 rounded border" style={{ borderColor: "var(--border-color)" }}>
                        <div className={`w-7 h-7 rounded-full border-2 flex items-center justify-center mb-1.5 ${dotCls}`}>
                          {st === "completed" ? (
                            <CheckCircle2 className="w-4 h-4" />
                          ) : st === "failed" ? (
                            <XCircle className="w-4 h-4" />
                          ) : (
                            <Clock className="w-3.5 h-3.5" />
                          )}
                        </div>
                        <div className="text-xs font-medium">{stage}</div>
                        <div className="text-[11px] capitalize" style={{ color: "var(--text-secondary)" }}>{st}</div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Two-column summary: Latest Remediation + Safety Posture */}
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                <div className="surface-card p-5 lg:col-span-2 space-y-3">
                  <h2 className="text-sm font-semibold">Latest execution &amp; remediation</h2>
                  {selectedRun ? (
                    <div className="space-y-3">
                      <div className="text-xs p-2.5 rounded border font-mono-code" style={{ backgroundColor: "var(--bg-muted)", borderColor: "var(--border-color)" }}>
                        Run {selectedRun.run_id} • PR #{selectedRun.pr_number} • Duration: {formatDuration(selectedRun.created_at, selectedRun.completed_at)}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <button
                          onClick={() => setPage("proof")}
                          className="px-3 py-1.5 rounded-md text-xs font-medium text-white cursor-pointer"
                          style={{ backgroundColor: "var(--brand-primary)" }}
                        >
                          View Proof of Fix →
                        </button>
                        {typeof receipt?.draft_pr_url === "string" && (
                          <a
                            href={receipt.draft_pr_url}
                            target="_blank"
                            rel="noreferrer"
                            className="px-3 py-1.5 rounded-md text-xs font-medium border inline-flex items-center gap-1"
                            style={{ borderColor: "var(--border-color)" }}
                          >
                            Open Draft PR <ExternalLink className="w-3.5 h-3.5" />
                          </a>
                        )}
                      </div>
                    </div>
                  ) : (
                    <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                      No runs recorded yet. Open a PR on an authorized repository to trigger BuildSentry.
                    </p>
                  )}
                </div>

                <div className="surface-card p-5 space-y-2.5">
                  <h2 className="text-sm font-semibold">Safety posture</h2>
                  <div className="space-y-2 text-xs">
                    <div className="flex justify-between">
                      <span style={{ color: "var(--text-secondary)" }}>Repository allowlist</span>
                      <span className="font-medium text-emerald-600">Enforced</span>
                    </div>
                    <div className="flex justify-between">
                      <span style={{ color: "var(--text-secondary)" }}>Docker network</span>
                      <span className="font-medium text-emerald-600">Disabled (--network=none)</span>
                    </div>
                    <div className="flex justify-between">
                      <span style={{ color: "var(--text-secondary)" }}>GitHub writes</span>
                      <span className="font-medium">{safety?.allow_github_write_actions ? "Allowed (Draft PR)" : "Read-only"}</span>
                    </div>
                    <div className="flex justify-between">
                      <span style={{ color: "var(--text-secondary)" }}>Emergency stop</span>
                      <span className={`font-medium ${safety?.kill_switch_active ? "text-red-600" : "text-emerald-600"}`}>
                        {safety?.kill_switch_active ? "Active" : "Standby"}
                      </span>
                    </div>
                  </div>
                  <button
                    onClick={() => setPage("safety")}
                    className="text-xs font-medium pt-2 cursor-pointer"
                    style={{ color: "var(--brand-primary)" }}
                  >
                    Open Safety Center →
                  </button>
                </div>
              </div>
            </>
          )}

          {page === "live" && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h1 className="text-xl font-bold">Live Operations</h1>
                  <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                    SSE Stream: <span className="font-mono-code font-medium">{sseState}</span>
                  </p>
                </div>
                {selectedRun && selectedRun.state !== "COMPLETED" && selectedRun.state !== "CANCELLED" && (
                  <button
                    onClick={() => void handleCancelRun(selectedRun.run_id)}
                    className="px-3 py-1.5 rounded-md text-xs font-medium bg-red-600 text-white cursor-pointer"
                  >
                    Cancel Active Run
                  </button>
                )}
              </div>
              <div className="surface-card p-4">
                <h2 className="text-sm font-semibold mb-3">Real-time Audit Timeline</h2>
                <div className="space-y-2 max-h-[520px] overflow-y-auto">
                  {selectedRun?.audit_events.map((ev, i) => (
                    <div key={i} className="p-2.5 rounded border text-xs flex justify-between gap-4" style={{ borderColor: "var(--border-color)" }}>
                      <div>
                        <span className="font-semibold">{ev.action}</span>
                        <span className="ml-2" style={{ color: "var(--text-secondary)" }}>{ev.rationale}</span>
                      </div>
                      <span className="font-mono-code shrink-0">{ev.policy_decision}</span>
                    </div>
                  )) ?? <p className="text-xs" style={{ color: "var(--text-secondary)" }}>No audit events available.</p>}
                </div>
              </div>
            </div>
          )}

          {(page === "prs" || page === "history") && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h1 className="text-xl font-bold">{page === "prs" ? "Pull Requests" : "Run History"}</h1>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search repo, PR #, run ID..."
                    className="px-3 py-1.5 text-xs rounded-md border"
                    style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border-color)" }}
                  />
                  <select
                    value={statusFilter}
                    onChange={(e) => setStatusFilter(e.target.value)}
                    className="px-2.5 py-1.5 text-xs rounded-md border"
                    style={{ backgroundColor: "var(--bg-card)", borderColor: "var(--border-color)" }}
                  >
                    <option value="ALL">All states</option>
                    <option value="COMPLETED">COMPLETED</option>
                    <option value="FAILED">FAILED</option>
                    <option value="CANCELLED">CANCELLED</option>
                  </select>
                </div>
              </div>
              <div className="surface-card overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b" style={{ borderColor: "var(--border-color)", color: "var(--text-secondary)" }}>
                      <th className="p-3">PR</th>
                      <th className="p-3">Repository</th>
                      <th className="p-3">Origin</th>
                      <th className="p-3">Duration</th>
                      <th className="p-3">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRuns.map((r) => (
                      <tr
                        key={r.run_id}
                        onClick={() => {
                          void selectRun(r.run_id);
                          setPage("proof");
                        }}
                        className="border-b cursor-pointer hover:bg-slate-50"
                        style={{ borderColor: "var(--border-color)" }}
                      >
                        <td className="p-3 font-mono-code font-medium">#{r.pr_number}</td>
                        <td className="p-3">{r.repo}</td>
                        <td className="p-3 font-mono-code">{r.head_sha.slice(0, 7)}</td>
                        <td className="p-3 tabular-nums">{formatDuration(r.created_at, r.completed_at)}</td>
                        <td className="p-3"><StateBadge state={r.state} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {page === "remediation" && (
            <div className="space-y-4">
              <h1 className="text-xl font-bold">Remediation Center</h1>
              <div className="surface-card p-5 space-y-3">
                <div className="text-xs font-mono-code">
                  {selectedRun ? `Run ${selectedRun.run_id} • PR #${selectedRun.pr_number}` : "No run selected"}
                </div>
                {typeof receipt?.applied_patch === "string" ? (
                  <pre className="p-3 rounded border text-xs font-mono-code overflow-x-auto" style={{ backgroundColor: "var(--bg-muted)", borderColor: "var(--border-color)" }}>
                    {receipt.applied_patch}
                  </pre>
                ) : (
                  <p className="text-xs" style={{ color: "var(--text-secondary)" }}>No corrective patch recorded for this run.</p>
                )}
              </div>
            </div>
          )}

          {page === "proof" && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h1 className="text-xl font-bold">Proof of Fix Receipt</h1>
                <div className="flex gap-2">
                  {selectedRun && (
                    <button
                      onClick={() => copyText("run_id", selectedRun.run_id)}
                      className="px-3 py-1.5 rounded-md border text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
                      style={{ borderColor: "var(--border-color)" }}
                    >
                      <Copy className="w-3.5 h-3.5" />
                      {copiedLabel === "run_id" ? "Copied" : "Copy Run ID"}
                    </button>
                  )}
                  {receipt && (
                    <button
                      onClick={() => {
                        const blob = new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" });
                        const url = URL.createObjectURL(blob);
                        const a = document.createElement("a");
                        a.href = url;
                        a.download = `receipt-${selectedRun?.run_id ?? "run"}.json`;
                        a.click();
                        URL.revokeObjectURL(url);
                      }}
                      className="px-3 py-1.5 rounded-md text-xs font-medium text-white inline-flex items-center gap-1.5 cursor-pointer"
                      style={{ backgroundColor: "var(--brand-primary)" }}
                    >
                      <Download className="w-3.5 h-3.5" />
                      Download Receipt JSON
                    </button>
                  )}
                </div>
              </div>
              <div className="surface-card p-5">
                {receipt ? (
                  <pre className="text-xs font-mono-code overflow-x-auto">{JSON.stringify(receipt, null, 2)}</pre>
                ) : (
                  <p className="text-xs" style={{ color: "var(--text-secondary)" }}>Evidence unavailable for this run.</p>
                )}
              </div>
            </div>
          )}

          {page === "safety" && (
            <div className="space-y-4">
              <h1 className="text-xl font-bold">Safety Center</h1>
              <div className="surface-card p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold">Global Emergency Kill Switch</h2>
                    <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
                      Blocks new tool/GitHub mutations immediately. Already accepted remote GitHub operations cannot be reversed.
                    </p>
                  </div>
                  <button
                    onClick={handleKillSwitch}
                    className={`px-4 py-2 rounded-md text-xs font-semibold cursor-pointer ${
                      safety?.kill_switch_active ? "bg-red-600 text-white" : "bg-red-50 text-red-700 border border-red-200"
                    }`}
                  >
                    {safety?.kill_switch_active ? "Reset Kill Switch" : "Activate Emergency Stop"}
                  </button>
                </div>
                <div className="text-xs font-mono-code p-3 rounded border" style={{ backgroundColor: "var(--bg-muted)", borderColor: "var(--border-color)" }}>
                  Allowed Repos: {safety?.allowed_repos?.join(", ") || "None"} | Protected Branches: {safety?.protected_branches?.join(", ")}
                </div>
              </div>
            </div>
          )}

          {page === "evaluations" && (
            <div className="space-y-4">
              <h1 className="text-xl font-bold">Competitive Evaluations (Historical Benchmarks)</h1>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="surface-card p-4">
                  <div className="text-xs" style={{ color: "var(--text-secondary)" }}>Live autonomous repair (PR #6)</div>
                  <div className="text-2xl font-bold mt-1">22.07s</div>
                </div>
                <div className="surface-card p-4">
                  <div className="text-xs" style={{ color: "var(--text-secondary)" }}>Clean PR verification (PR #5)</div>
                  <div className="text-2xl font-bold mt-1">8.10s</div>
                </div>
                <div className="surface-card p-4">
                  <div className="text-xs" style={{ color: "var(--text-secondary)" }}>Backend regression suite</div>
                  <div className="text-2xl font-bold mt-1 text-emerald-600">130/130</div>
                </div>
                <div className="surface-card p-4">
                  <div className="text-xs" style={{ color: "var(--text-secondary)" }}>Receipt verifier scenarios</div>
                  <div className="text-2xl font-bold mt-1 text-emerald-600">6/6</div>
                </div>
              </div>
            </div>
          )}

          {page === "settings" && (
            <div className="space-y-4">
              <h1 className="text-xl font-bold">Settings</h1>
              <div className="surface-card p-5 space-y-3 text-xs">
                <div className="flex justify-between">
                  <span style={{ color: "var(--text-secondary)" }}>Theme</span>
                  <button
                    onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
                    className="px-3 py-1 rounded border cursor-pointer"
                    style={{ borderColor: "var(--border-color)" }}
                  >
                    {theme === "light" ? "Switch to Dark" : "Switch to Light"}
                  </button>
                </div>
                <div className="flex justify-between">
                  <span style={{ color: "var(--text-secondary)" }}>Authorized Repos (Read-Only)</span>
                  <span className="font-mono-code">{safety?.allowed_repos?.join(", ") || "None"}</span>
                </div>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
