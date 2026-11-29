export interface OverviewData {
  agent_available: boolean;
  kill_switch_active: boolean;
  allowed_repos: string[];
  remediation_allowed_repos: string[];
  total_runs: number;
  active_runs: number;
  completed_runs: number;
  failed_and_escalated_runs: number;
  cancelled_runs: number;
}

export interface SafetyStatus {
  kill_switch_active: boolean;
  allow_github_write_actions: boolean;
  allow_autonomous_remediation: boolean;
  sandbox_network_disabled: boolean;
  allowed_repos: string[];
  remediation_allowed_repos: string[];
  protected_branches: string[];
  blocked_operations: string[];
  budgets: {
    max_agent_steps: number;
    max_patch_retries: number;
    max_run_duration_seconds: number;
    max_model_calls: number;
    max_model_tokens: number;
    max_patch_files: number;
    max_patch_lines: number;
  };
}

export interface RunSummary {
  run_id: string;
  job_id: string | null;
  repo: string;
  pr_number: number;
  head_sha: string;
  base_branch: string;
  head_branch: string;
  state: string;
  step_count: number;
  patch_retries: number;
  model_calls: number;
  model_tokens: number;
  error_message: string | null;
  final_summary: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface StateTransition {
  id: number;
  run_id: string;
  from_state: string;
  to_state: string;
  rationale: string;
  timestamp: string;
}

export interface AuditEvent {
  id: number;
  run_id: string;
  timestamp: string;
  actor: string;
  state: string;
  action: string;
  rationale: string;
  tool_name: string | null;
  sanitized_params_json: string | null;
  policy_decision: string | null;
  policy_reason: string | null;
  sanitized_result_json: string | null;
  error: string | null;
  retry_count: number;
}

export interface RunDetail extends RunSummary {
  transitions: StateTransition[];
  audit_events: AuditEvent[];
}

export interface TraceEvent {
  timestamp: string;
  run_id: string;
  event_type: string;
  payload: Record<string, unknown>;
}
