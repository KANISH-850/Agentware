import {
  Activity,
  ArrowRight,
  CheckCircle2,
  ClipboardCheck,
  Code2,
  Container,
  Cpu,
  ExternalLink,
  FileCheck2,
  GitPullRequest,
  KeyRound,
  Lock,
  Shield,
  ShieldAlert,
  Sparkles,
  Terminal,
} from "lucide-react";

interface LandingPageProps {
  onLaunchDashboard: () => void;
}

const WORKFLOW_STEPS = [
  { title: "GitHub Event", desc: "Signed pull_request webhook received via restricted proxy." },
  { title: "Detect", desc: "Reproduces failing tests inside --network none Docker." },
  { title: "Diagnose", desc: "Gemini analyzes diff & CI logs to isolate root cause." },
  { title: "Repair", desc: "Generates minimal corrective patch under policy rules." },
  { title: "Verify", desc: "Re-runs test suite in Docker to confirm passing fix." },
  { title: "Draft PR", desc: "Publishes verified commit & Proof of Fix receipt." },
];

const CORE_FEATURES = [
  { icon: GitPullRequest, title: "Autonomous regression detection", desc: "Triggers automatically on GitHub PR events without manual prompts." },
  { icon: Sparkles, title: "Gemini-powered reasoning", desc: "Diagnoses root causes from untrusted diffs and CI failure logs." },
  { icon: Code2, title: "Automated corrective patch", desc: "Generates minimal diffs bounded by file, line, and retry limits." },
  { icon: Container, title: "Docker-isolated verification", desc: "Executes tests in ephemeral --network none containers." },
  { icon: ClipboardCheck, title: "Proof of Fix", desc: "Structured evidence receipt with before/after outputs and patch SHA-256." },
  { icon: ShieldAlert, title: "Emergency kill switch", desc: "Persistent global stop blocks new tool and GitHub mutations." },
  { icon: Activity, title: "Real-time monitoring", desc: "Authenticated fetch-based SSE stream with live state transitions." },
  { icon: FileCheck2, title: "Structured audit trails", desc: "Every policy decision and tool call recorded in SQLite." },
];

const TECH_STACK = [
  "Google Gemini",
  "Python",
  "FastAPI",
  "React",
  "TypeScript",
  "Docker",
  "SQLite",
  "GitHub",
];

export function LandingPage({ onLaunchDashboard }: LandingPageProps) {
  return (
    <div className="min-h-screen bg-[#F1F5F9] text-[#0F172A]">
      {/* 1. Navigation Bar */}
      <header className="sticky top-0 z-30 bg-white/95 backdrop-blur border-b border-[#E2E8F0]">
        <div className="max-w-6xl mx-auto px-6 h-16 flex items-center justify-between gap-4">
          <a href="#top" className="flex items-center gap-2.5 font-semibold text-base text-[#0F172A]">
            <span className="w-8 h-8 rounded-lg bg-[#0F766E] text-white flex items-center justify-center">
              <Shield className="w-4 h-4" />
            </span>
            BuildSentry
          </a>
          <nav className="hidden md:flex items-center gap-6 text-sm text-[#64748B]">
            <a href="#top" className="hover:text-[#0F172A]">Home</a>
            <a href="#how-it-works" className="hover:text-[#0F172A]">How It Works</a>
            <a href="#features" className="hover:text-[#0F172A]">Features</a>
            <a href="#technology" className="hover:text-[#0F172A]">Technology</a>
            <a href="#setup" className="hover:text-[#0F172A]">Documentation</a>
            <a
              href="https://github.com/KANISH-850/Agentware"
              target="_blank"
              rel="noreferrer"
              className="hover:text-[#0F172A] inline-flex items-center gap-1"
            >
              GitHub <ExternalLink className="w-3.5 h-3.5" />
            </a>
          </nav>
          <button
            onClick={onLaunchDashboard}
            className="px-4 py-2 rounded-lg text-sm font-medium text-white bg-[#0F766E] hover:bg-[#115E59] cursor-pointer transition-colors"
          >
            Launch Dashboard
          </button>
        </div>
      </header>

      {/* 2. Hero Section */}
      <section id="top" className="max-w-6xl mx-auto px-6 pt-16 pb-14">
        <div className="max-w-3xl">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs font-medium bg-teal-50 text-[#0F766E] border border-teal-200 mb-5">
            AGENTWARE 2026 • Developer Workflow
          </div>
          <h1 className="text-4xl sm:text-5xl font-bold tracking-tight text-[#0F172A] leading-tight">
            Autonomous Software Repair. Verified by Evidence.
          </h1>
          <p className="mt-4 text-lg text-[#64748B] leading-relaxed">
            BuildSentry automatically detects, diagnoses, repairs and verifies GitHub software regressions using AI reasoning, isolated Docker execution and deterministic safety policies.
          </p>
          <p className="mt-3 text-sm font-semibold text-[#0F766E]">
            Don&apos;t trust the suggestion. Trust the evidence.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <button
              onClick={onLaunchDashboard}
              className="px-5 py-2.5 rounded-lg text-sm font-semibold text-white bg-[#0F766E] hover:bg-[#115E59] inline-flex items-center gap-2 cursor-pointer"
            >
              Launch Dashboard <ArrowRight className="w-4 h-4" />
            </button>
            <a
              href="https://github.com/KANISH-850/Agentware"
              target="_blank"
              rel="noreferrer"
              className="px-5 py-2.5 rounded-lg text-sm font-semibold text-[#0F172A] bg-white border border-[#E2E8F0] hover:bg-slate-50 inline-flex items-center gap-2"
            >
              View GitHub Repository <ExternalLink className="w-4 h-4" />
            </a>
          </div>
        </div>
      </section>

      {/* 3. Choose Your Experience */}
      <section className="max-w-6xl mx-auto px-6 py-10">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="bg-white border border-[#E2E8F0] rounded-xl p-6 shadow-xs flex flex-col justify-between">
            <div>
              <h2 className="text-lg font-semibold">Explore Demo</h2>
              <p className="text-sm text-[#64748B] mt-1">
                Inspect recorded execution evidence, remediation diffs, and Proof of Fix receipts in the operator dashboard.
              </p>
              <ul className="mt-4 space-y-2 text-sm text-[#334155]">
                <li className="flex items-center gap-2"><CheckCircle2 className="w-4 h-4 text-[#16A34A]" /> Explore recorded or simulated execution evidence</li>
                <li className="flex items-center gap-2"><CheckCircle2 className="w-4 h-4 text-[#16A34A]" /> Inspect remediation results and Proof of Fix</li>
                <li className="flex items-center gap-2"><CheckCircle2 className="w-4 h-4 text-[#16A34A]" /> No external API credentials or real GitHub mutations</li>
              </ul>
            </div>
            <button
              onClick={onLaunchDashboard}
              className="mt-6 w-full py-2.5 rounded-lg text-sm font-semibold text-white bg-[#0F766E] hover:bg-[#115E59] cursor-pointer"
            >
              Explore Demo
            </button>
          </div>

          <div className="bg-white border border-[#E2E8F0] rounded-xl p-6 shadow-xs flex flex-col justify-between">
            <div>
              <h2 className="text-lg font-semibold">Configure Live Agent</h2>
              <p className="text-sm text-[#64748B] mt-1">
                Deploy BuildSentry against your own authorized GitHub repository with your own credentials.
              </p>
              <ul className="mt-4 space-y-2 text-sm text-[#334155]">
                <li className="flex items-center gap-2"><Lock className="w-4 h-4 text-[#0F766E]" /> Connect your own authorized GitHub repository</li>
                <li className="flex items-center gap-2"><KeyRound className="w-4 h-4 text-[#0F766E]" /> Configure GitHub token, Gemini key &amp; webhook secret</li>
                <li className="flex items-center gap-2"><Shield className="w-4 h-4 text-[#0F766E]" /> Enable authorized autonomous draft PRs</li>
              </ul>
            </div>
            <a
              href="#setup"
              className="mt-6 w-full py-2.5 rounded-lg text-sm font-semibold text-center text-[#0F172A] bg-slate-50 border border-[#E2E8F0] hover:bg-slate-100"
            >
              Setup Instructions
            </a>
          </div>
        </div>
      </section>

      {/* 4. How It Works */}
      <section id="how-it-works" className="max-w-6xl mx-auto px-6 py-12">
        <h2 className="text-2xl font-bold mb-6">How It Works</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-4">
          {WORKFLOW_STEPS.map((step, i) => (
            <div key={step.title} className="bg-white border border-[#E2E8F0] rounded-xl p-4">
              <div className="text-xs font-mono font-semibold text-[#0F766E] mb-1">0{i + 1}</div>
              <div className="text-sm font-semibold mb-1">{step.title}</div>
              <p className="text-xs text-[#64748B]">{step.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* 5. Core Features */}
      <section id="features" className="max-w-6xl mx-auto px-6 py-12">
        <h2 className="text-2xl font-bold mb-6">Core Features</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {CORE_FEATURES.map((f) => {
            const Icon = f.icon;
            return (
              <div key={f.title} className="bg-white border border-[#E2E8F0] rounded-xl p-5">
                <Icon className="w-5 h-5 text-[#0F766E] mb-3" />
                <div className="text-sm font-semibold mb-1">{f.title}</div>
                <p className="text-xs text-[#64748B]">{f.desc}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* 6. Historical Evaluation */}
      <section className="max-w-6xl mx-auto px-6 py-12">
        <div className="flex items-baseline justify-between mb-6">
          <h2 className="text-2xl font-bold">Historical Evaluation</h2>
          <span className="text-xs text-[#64748B]">Saved historical benchmark evidence</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-white border border-[#E2E8F0] rounded-xl p-5">
            <div className="text-2xl font-bold text-[#0F766E]">22.07 seconds</div>
            <div className="text-xs text-[#64748B] mt-1">Live autonomous repair (PR #6 → PR #7)</div>
          </div>
          <div className="bg-white border border-[#E2E8F0] rounded-xl p-5">
            <div className="text-2xl font-bold text-[#0F766E]">8.10 seconds</div>
            <div className="text-xs text-[#64748B] mt-1">Clean PR verification (PR #5)</div>
          </div>
          <div className="bg-white border border-[#E2E8F0] rounded-xl p-5">
            <div className="text-2xl font-bold text-[#16A34A]">130/130</div>
            <div className="text-xs text-[#64748B] mt-1">Backend regression tests passed</div>
          </div>
          <div className="bg-white border border-[#E2E8F0] rounded-xl p-5">
            <div className="text-2xl font-bold text-[#16A34A]">6/6</div>
            <div className="text-xs text-[#64748B] mt-1">Receipt validation scenarios</div>
          </div>
        </div>
      </section>

      {/* 7. Technology Stack */}
      <section id="technology" className="max-w-6xl mx-auto px-6 py-12">
        <h2 className="text-2xl font-bold mb-6">Technology Stack</h2>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          {TECH_STACK.map((t) => (
            <div key={t} className="bg-white border border-[#E2E8F0] rounded-xl p-4 flex items-center gap-2.5 text-sm font-medium">
              <Cpu className="w-4 h-4 text-[#0F766E]" />
              {t}
            </div>
          ))}
        </div>
      </section>

      {/* 8. Developer Setup */}
      <section id="setup" className="max-w-6xl mx-auto px-6 py-12">
        <div className="bg-white border border-[#E2E8F0] rounded-xl p-6">
          <div className="flex items-center gap-2 mb-3">
            <Terminal className="w-5 h-5 text-[#0F766E]" />
            <h2 className="text-xl font-bold">Developer Setup</h2>
          </div>
          <p className="text-sm text-[#64748B] mb-4">
            Configure your own credentials and repository allowlists in your own deployment (<code className="font-mono">.env</code>):
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
            <div className="p-3.5 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0]">
              <span className="font-semibold">Operator token</span> — Dashboard authentication.
            </div>
            <div className="p-3.5 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0]">
              <span className="font-semibold">GitHub token</span> — Authorized repository operations.
            </div>
            <div className="p-3.5 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0]">
              <span className="font-semibold">Gemini API key</span> — AI reasoning.
            </div>
            <div className="p-3.5 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0]">
              <span className="font-semibold">Webhook secret</span> — GitHub event verification.
            </div>
          </div>
        </div>
      </section>

      {/* 9. Footer */}
      <footer className="border-t border-[#E2E8F0] bg-white mt-12">
        <div className="max-w-6xl mx-auto px-6 py-8 flex flex-col sm:flex-row items-center justify-between gap-4 text-sm text-[#64748B]">
          <div>
            <span className="font-semibold text-[#0F172A]">BuildSentry</span> — Detect. Diagnose. Repair. Verify.
          </div>
          <div>AGENTWARE 2026 — Developer Workflow</div>
          <div className="flex items-center gap-4">
            <a href="https://github.com/KANISH-850/Agentware" target="_blank" rel="noreferrer" className="hover:text-[#0F172A]">
              GitHub Repository
            </a>
            <a href="#setup" className="hover:text-[#0F172A]">Setup Docs</a>
          </div>
        </div>
      </footer>
    </div>
  );
}
