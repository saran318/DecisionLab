import { useEffect, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Compass,
  HelpCircle,
  Mail,
  RefreshCw,
  Scale,
  Shield,
  Sparkles,
} from "lucide-react";

function usePageMeta(title: string, description: string) {
  useEffect(() => {
    document.title = `${title} · DecisionLab`;
    let meta = document.querySelector('meta[name="description"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.setAttribute("name", "description");
      document.head.appendChild(meta);
    }
    meta.setAttribute("content", description);
  }, [title, description]);
}

function SupportShell({
  eyebrow,
  title,
  subtitle,
  icon,
  children,
}: {
  eyebrow: string;
  title: string;
  subtitle: string;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <article className="support-page">
      <div className="support-crt-banner">
        <div className="support-crt-eyebrow">
          {icon}
          <span>{eyebrow}</span>
        </div>
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </div>
      <div className="support-body">{children}</div>
      <div className="support-actions">
        <Link className="primary-action" to="/workspace">
          Open Workspace <ArrowRight size={16} />
        </Link>
        <Link className="secondary-action" to="/">
          Back to Assistant
        </Link>
      </div>
    </article>
  );
}

function ReviewNotice({ text }: { text: string }) {
  return (
    <div className="support-review-flag" role="note">
      <AlertTriangle size={18} aria-hidden="true" />
      <span>
        <strong>Owner review required:</strong> {text}
      </span>
    </div>
  );
}

export function AboutPage() {
  usePageMeta(
    "About Us",
    "Learn about DecisionLab, how deterministic weighted scoring pairs with guarded AI assistance, and the core technology behind the DL-1 workbench.",
  );
  return (
    <SupportShell
      eyebrow="SYSTEM BRIEFING"
      title="About DecisionLab"
      subtitle="Clear, auditable decision support for multi-criteria choices—combining deterministic backend math with a guarded AI assistant."
      icon={<Compass size={16} aria-hidden="true" />}
    >
      <section className="support-section">
        <h2>Project Purpose</h2>
        <p>
          DecisionLab helps people compare competing options—such as laptops, phones, job offers, or tools—without
          relying on guesswork or opaque AI opinions. Every ranking is calculated strictly from numeric inputs and
          criterion weights that you explicitly review and approve.
        </p>
      </section>
      <section className="support-grid">
        <div className="support-card">
          <h3>Deterministic Scoring Engine</h3>
          <p>
            Python backend calculates normalized weighted scores and tie detection using reproducible formulas. No
            AI-invented math or hidden adjustments.
          </p>
        </div>
        <div className="support-card">
          <h3>Explicit Weight Approval</h3>
          <p>
            Neither the Workspace nor the Assistant can score a decision until you explicitly approve the current
            weights and revision.
          </p>
        </div>
        <div className="support-card">
          <h3>Flip-Point Sensitivity</h3>
          <p>
            Find the exact weight change required for another option to overtake the winner, and explore alternatives
            safely in the What-If Playground.
          </p>
        </div>
        <div className="support-card">
          <h3>Guarded AI &amp; MCP Tools</h3>
          <p>
            The conversational assistant uses structured MCP tools (<code>check_inputs</code>,{" "}
            <code>score_options</code>, <code>find_flip_points</code>) behind a rule engine with per-account usage
            limits.
          </p>
        </div>
      </section>
      <section className="support-section">
        <h2>Core Technology</h2>
        <ul className="support-list">
          <li><strong>Frontend:</strong> React 19, TypeScript, Vite, Recharts</li>
          <li><strong>Backend:</strong> FastAPI (Python), Pydantic v2, MCP stdio server</li>
          <li><strong>Authentication:</strong> Amazon Cognito (email/password + Google OAuth2 PKCE)</li>
          <li><strong>Persistence:</strong> PostgreSQL with owner-scoped Row-Level Security (local fallback in dev)</li>
        </ul>
      </section>
    </SupportShell>
  );
}

export function HowItWorksPage() {
  usePageMeta(
    "How It Works",
    "Step-by-step guide to creating a decision, entering criteria and values, approving weights, and testing flip points in DecisionLab.",
  );
  const steps = [
    ["01", "Define your decision", "Start blank, pick one of five built-in templates, or describe your choice in the Assistant."],
    ["02", "Add options", "List at least two alternatives you are comparing (for example, Atlas, Meridian, and Northstar)."],
    ["03", "Choose criteria & direction", "Define what matters, whether higher or lower values are better, and assign weights from 0 to 10."],
    ["04", "Enter evaluation values", "Provide positive numeric values for every option-criterion pair. Missing values are flagged clearly."],
    ["05", "Review & approve weights", "Verify the raw weights and normalized percentages. Scoring stays blocked until you explicitly approve."],
    ["06", "Score, inspect & test What-Ifs", "View exact rankings, sensitivity flip points, and simulate alternative weights without altering your approved record."],
  ];
  return (
    <SupportShell
      eyebrow="OPERATING MANUAL"
      title="How It Works"
      subtitle="Six transparent steps from a messy choice to a verified, reproducible ranking."
      icon={<BookOpen size={16} aria-hidden="true" />}
    >
      <ol className="support-steps">
        {steps.map(([num, heading, body]) => (
          <li key={num} className="support-step-card">
            <span className="support-step-num">{num}</span>
            <div>
              <h3>{heading}</h3>
              <p>{body}</p>
            </div>
          </li>
        ))}
      </ol>
    </SupportShell>
  );
}

export function FaqPage() {
  usePageMeta(
    "FAQ",
    "Frequently asked questions about DecisionLab scoring math, AI assistance, weight approval, privacy, and usage limits.",
  );
  const items = [
    {
      q: "Does the AI calculate my scores?",
      a: "No. Scores and flip points are calculated strictly by the deterministic Python backend engine. The AI assistant helps gather inputs, critique trade-offs, and invoke backend calculation tools.",
    },
    {
      q: "Why is scoring blocked until I approve weights?",
      a: "Explicit approval guarantees that rankings reflect your priorities rather than unreviewed suggestions. Whenever you change options, criteria, values, or weights, previous approvals are invalidated automatically.",
    },
    {
      q: "What happens if I change weights in the What-If Playground?",
      a: "Simulations run in an isolated read-only mode on the Results page. Your approved decision, saved history, and approval status are never modified.",
    },
    {
      q: "Are my decisions private to my account?",
      a: "When authentication is enabled, decisions, chat sessions, and daily usage counters are scoped to your verified Cognito user identifier with PostgreSQL Row-Level Security.",
    },
    {
      q: "What are the AI usage limits?",
      a: "Each account can send up to 30 AI messages per UTC day (max 5 requests/minute, 1 concurrent request, 4,000 characters/message). Global daily and monthly caps protect service availability.",
    },
    {
      q: "Can I still use DecisionLab if AI limits are reached?",
      a: "Yes. Manual decision building, weight approval, deterministic scoring, flip-point analysis, and the What-If Playground do not consume AI quotas.",
    },
  ];
  return (
    <SupportShell
      eyebrow="FIELD FAQ"
      title="Frequently Asked Questions"
      subtitle="Answers covering scoring accuracy, AI guardrails, approval workflow, privacy, and quotas."
      icon={<HelpCircle size={16} aria-hidden="true" />}
    >
      <div className="support-faq-list">
        {items.map((item) => (
          <details key={item.q} className="support-faq-item">
            <summary>{item.q}</summary>
            <p>{item.a}</p>
          </details>
        ))}
      </div>
    </SupportShell>
  );
}

export function PrivacyPolicyPage() {
  usePageMeta(
    "Privacy Policy",
    "Overview of DecisionLab authentication, stored decision data, AI processing, third-party services, and retention.",
  );
  return (
    <SupportShell
      eyebrow="DATA NOTICE"
      title="Privacy Policy"
      subtitle="Draft operational summary describing how DecisionLab V1 handles account, decision, and AI request data."
      icon={<Shield size={16} aria-hidden="true" />}
    >
      <ReviewNotice text="This is an accurate technical draft based on current code—not reviewed legal advice. Finalize legal entity name, governing jurisdiction, data controller contact email, and formal retention windows before public launch." />
      <section className="support-section">
        <h2>Authentication</h2>
        <p>
          When enabled, user sign-in is handled by Amazon Cognito (supporting email/password and Google OAuth2 with
          PKCE). DecisionLab's backend verifies Cognito RS256 access tokens and never stores your plaintext password.
        </p>
      </section>
      <section className="support-section">
        <h2>Stored Data</h2>
        <ul className="support-list">
          <li><strong>Decisions &amp; results:</strong> Saved options, criteria, weights, values, rankings, and revisions scoped to your account ID.</li>
          <li><strong>Chat sessions:</strong> Conversation messages and non-authoritative decision context. Active weight approvals and API keys are never persisted.</li>
          <li><strong>Usage ledger:</strong> Per-account daily message counts, timestamps, model/provider names, outcome status, and token counts (never raw prompts or responses).</li>
        </ul>
      </section>
      <section className="support-section">
        <h2>Third-Party Services &amp; AI Processing</h2>
        <p>
          Prompts submitted to the conversational assistant are forwarded to the configured primary AI model provider
          (for example, NVIDIA) solely to generate assistant responses and structured tool calls. When automatic
          fallback is enabled and the primary provider is temporarily unavailable or rate-limited, prompts may also
          be processed by <strong>OpenRouter</strong> using verified zero-cost models (<code>openrouter/free</code>{" "}
          or <code>:free</code>-suffixed decision models). Manual Workspace scoring runs strictly on the DecisionLab
          backend without sending data to external AI providers.
        </p>
      </section>
      <section className="support-section">
        <h2>Data Retention &amp; Deletion</h2>
        <p>
          Persisted chat sessions are purged after the configured retention window (default 7 days of inactivity).
          Account deletion and formal data export workflows require owner policy confirmation before public launch.
        </p>
      </section>
    </SupportShell>
  );
}

export function TermsPage() {
  usePageMeta(
    "Terms of Service",
    "Terms covering acceptable use, AI limitations, and user responsibility when using DecisionLab.",
  );
  return (
    <SupportShell
      eyebrow="TERMS DRAFT"
      title="Terms of Service"
      subtitle="Usage expectations, AI limitations, and decision-making responsibility for DecisionLab V1."
      icon={<Scale size={16} aria-hidden="true" />}
    >
      <ReviewNotice text="Draft terms summarizing technical boundaries only. Confirm legal entity, governing law, dispute process, and formal warranty/liability wording with the project owner or counsel before public launch." />
      <section className="support-section">
        <h2>Acceptable Use</h2>
        <p>
          Do not attempt to bypass authentication, account isolation, rate limits, or usage quotas. Do not submit
          unlawful, abusive, or sensitive regulated data (such as medical records, payment numbers, or secrets) into
          assistant prompts.
        </p>
      </section>
      <section className="support-section">
        <h2>AI Limitations</h2>
        <p>
          Conversational AI responses can be incomplete or inaccurate. DecisionLab verifies mathematical scores in
          the deterministic backend engine, but cannot independently verify real-world facts or values you supply.
        </p>
      </section>
      <section className="support-section">
        <h2>Decision-Making Responsibility</h2>
        <p>
          DecisionLab is a decision-support tool, not professional financial, medical, or legal advice. You remain
          solely responsible for verifying inputs, reviewing weights, and making final decisions.
        </p>
      </section>
    </SupportShell>
  );
}

export function ContactPage() {
  usePageMeta(
    "Contact Us",
    "Support and contact information placeholder for DecisionLab V1.",
  );
  return (
    <SupportShell
      eyebrow="SUPPORT DESK"
      title="Contact Us"
      subtitle="Reach the DecisionLab maintainer for bug reports, account questions, or feedback."
      icon={<Mail size={16} aria-hidden="true" />}
    >
      <ReviewNotice text="No public support email, mailing address, or issue-tracker URL has been configured yet. Provide the official contact details before public deployment." />
      <section className="support-grid">
        <div className="support-card">
          <h3>Support Email</h3>
          <p className="support-placeholder">[Owner to provide official support email]</p>
        </div>
        <div className="support-card">
          <h3>Bug Reports &amp; Feedback</h3>
          <p className="support-placeholder">[Owner to provide repository or support portal URL]</p>
        </div>
      </section>
      <section className="support-section">
        <h2>Helpful Details to Include</h2>
        <ul className="support-list">
          <li>The page you were using (Assistant, Workspace, Results, or History)</li>
          <li>Steps to reproduce the issue and any visible error message</li>
          <li><strong>Never send passwords, tokens, or API keys.</strong></li>
        </ul>
      </section>
    </SupportShell>
  );
}

export function AiUsagePolicyPage() {
  usePageMeta(
    "AI Usage Policy",
    "Daily quotas, rate limits, message size limits, and fair usage rules enforced by DecisionLab.",
  );
  return (
    <SupportShell
      eyebrow="QUOTA SPECIFICATION"
      title="AI Usage Policy"
      subtitle="Clear, backend-enforced limits keeping DecisionLab reliable and sustainable."
      icon={<Sparkles size={16} aria-hidden="true" />}
    >
      <section className="support-section">
        <h2>Enforced Default Limits</h2>
        <div className="support-table-wrap">
          <table className="support-table">
            <thead>
              <tr>
                <th>Limit</th>
                <th>Default Value</th>
                <th>Scope</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Daily AI messages</td>
                <td>30 messages / UTC day</td>
                <td>Per account</td>
              </tr>
              <tr>
                <td>Request rate limit</td>
                <td>5 requests / minute</td>
                <td>Per account</td>
              </tr>
              <tr>
                <td>Concurrent AI requests</td>
                <td>1 active request</td>
                <td>Per account</td>
              </tr>
              <tr>
                <td>Maximum message length</td>
                <td>4,000 characters</td>
                <td>Per message</td>
              </tr>
              <tr>
                <td>Global daily provider calls</td>
                <td>500 calls / UTC day</td>
                <td>Entire service</td>
              </tr>
              <tr>
                <td>Global monthly provider calls</td>
                <td>10,000 calls / UTC month</td>
                <td>Entire service</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section className="support-section">
        <h2>Fair Usage Notes</h2>
        <ul className="support-list">
          <li>A single assistant turn may perform multiple backend model calls (up to 8 max per turn) including tool follow-ups and retries.</li>
          <li>Creating accounts or clearing browser storage to evade per-account limits is prohibited.</li>
          <li>When limits are reached, all manual Workspace tools, scoring, and flip-point analysis remain available.</li>
        </ul>
      </section>
    </SupportShell>
  );
}

export function NotFoundSupportPage() {
  usePageMeta("Page Not Found", "The requested page could not be found in DecisionLab.");
  return (
    <SupportShell
      eyebrow="ERROR 404"
      title="Page not found"
      subtitle="The requested route does not exist on this DL-1 terminal."
      icon={<AlertTriangle size={16} aria-hidden="true" />}
    >
      <p>Check the URL or use the navigation links below to return to the Assistant or Workspace.</p>
    </SupportShell>
  );
}

export function ErrorSupportPage() {
  usePageMeta("Unexpected Error", "Recovery page for unexpected DecisionLab application errors.");
  return (
    <SupportShell
      eyebrow="SYSTEM RECOVERY"
      title="Something went wrong"
      subtitle="An unexpected application error occurred. Your saved decisions and local drafts remain protected."
      icon={<AlertTriangle size={16} aria-hidden="true" />}
    >
      <p>Try reloading the page or returning to the Workspace. If the issue persists, share the steps to reproduce with support.</p>
      <div className="support-inline-actions">
        <button type="button" className="workspace-utility-btn" onClick={() => window.location.reload()}>
          <RefreshCw size={15} aria-hidden="true" /> Reload page
        </button>
      </div>
    </SupportShell>
  );
}
