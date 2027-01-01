import React from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { MessageSquare, ChartNoAxesColumnIncreasing, History, Layers3 } from "lucide-react";

import { apiRequest } from "./api";
import { DecisionProvider, useDecisionState, type Draft, type DraftStatus } from "./decisionState";
import { AuthProvider, useAuth } from "./auth";
import { KeySoundControl } from "./components/KeySoundControl";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { SiteFooter } from "./components/SiteFooter";
import { AssistantPage } from "./pages/AssistantPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import { ResultsPage } from "./pages/ResultsPage";
import { HistoryPage } from "./pages/HistoryPage";
import {
  AboutPage,
  AiUsagePolicyPage,
  ContactPage,
  ErrorSupportPage,
  FaqPage,
  HowItWorksPage,
  NotFoundSupportPage,
  PrivacyPolicyPage,
  TermsPage,
} from "./pages/SupportPages";
import {
  AccountSettingsPage,
  ForgotPasswordPage,
  LoginPage,
  OAuthCallbackPage,
  RegisterPage,
  ResetPasswordPage,
  VerifyEmailPage,
} from "./pages/AuthPages";

function Brand() {
  return (
    <Link className="brand" to="/" aria-label="DecisionLab home">
      <img src="/DecisionLab-DL1.svg" alt="" className="brand-logo" width={64} height={58} />
      <span className="brand-word">DecisionLab</span>
      <span className="nameplate">DL-1</span>
    </Link>
  );
}

function DraftStatusPill({
  status,
  error,
}: {
  status: DraftStatus;
  error: string | null;
}) {
  if (status === "idle") return null;
  const label =
    status === "saving"
      ? "Saving…"
      : status === "saved"
        ? "Draft saved"
        : status === "unsaved"
          ? "Unsaved changes"
          : status === "recovered"
            ? "Draft recovered"
            : error || "Save failed";
  return (
    <span
      className={`draft-status-pill is-${status}`}
      role="status"
      aria-live="polite"
      title={error || undefined}
    >
      {label}
    </span>
  );
}

// Check the local service only when the assistant is in use. Editing a draft stays offline.
function useServiceStatus(enabled: boolean) {
  const [status, setStatus] = React.useState<"checking" | "offline" | "configured" | "unconfigured">("checking");
  React.useEffect(() => {
    if (!enabled) {
      setStatus("checking");
      return;
    }
    let request: AbortController | undefined;
    const check = async () => {
      request?.abort();
      const controller = new AbortController();
      request = controller;
      try {
        const result = await apiRequest<{ configured: boolean }>("/api/chat/status", {
          signal: controller.signal, maxRetries: 0, timeoutMs: 5000,
        });
        if (!controller.signal.aborted) {
          setStatus(typeof result?.configured !== "boolean" ? "offline" : result.configured ? "configured" : "unconfigured");
        }
      } catch {
        if (!controller.signal.aborted) setStatus("offline");
      }
    };
    const offline = () => {
      request?.abort();
      setStatus("offline");
    };
    void check();
    window.addEventListener("online", check);
    window.addEventListener("offline", offline);
    window.addEventListener("focus", check);
    return () => {
      request?.abort();
      window.removeEventListener("online", check);
      window.removeEventListener("offline", offline);
      window.removeEventListener("focus", check);
    };
  }, [enabled]);
  return { service: enabled ? status : "local", setStatus } as const;
}

function AppShell() {
  const {
    state,
    dispatch,
    scoringKey,
    isApproved,
    isResultsOutdated,
    isDirty,
    draftStatus,
    draftError,
    pendingRecovery,
    restoreRecoveredDraft,
    discardRecoveredDraft,
    continueWithSavedVersion,
  } = useDecisionState();
  const { draft, scoreResult, flipPoints, savedSnapshot, isHistorical } = state;
  const { user, authEnabled, authReady, signOut } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const isAuthRoute = [
    "/login",
    "/register",
    "/verify-email",
    "/forgot-password",
    "/reset-password",
    "/auth/callback",
  ].includes(location.pathname);
  const isProtectedRoute = [
    "/",
    "/assistant",
    "/workspace",
    "/results",
    "/history",
    "/account",
  ].includes(location.pathname);
  const requireLogin = authEnabled && authReady && !user && isProtectedRoute;
  const restoringAuth = authEnabled && !authReady && isProtectedRoute;

  const assistantActive = ["/", "/assistant"].includes(location.pathname) && !requireLogin;
  const { service, setStatus } = useServiceStatus(assistantActive);
  const systemLabel = {
    local: "System ready", checking: "Checking", offline: "API offline",
    configured: "System online", unconfigured: "API online",
  }[service];

  const setDraft: React.Dispatch<React.SetStateAction<Draft>> = (updater) =>
    dispatch({ type: "SET_DRAFT", updater });

  const startExample = () => dispatch({ type: "LOAD_EXAMPLE" });
  const resetDraft = () => dispatch({ type: "RESET_DRAFT" });

  const assistantElement = (
    <AssistantPage
      service={service}
      onServiceChange={setStatus}
      draft={draft}
      scoreResult={scoreResult}
      scoringKey={scoringKey}
      isApproved={isApproved}
      isResultsOutdated={isResultsOutdated}
      onApplyProposal={(proposal, mode) =>
        dispatch({ type: "APPLY_PROPOSAL", proposal, mode })
      }
    />
  );

  const showMainChrome = !isAuthRoute && !requireLogin && !restoringAuth;

  return (
    <>
      {showMainChrome && (
      <header className="site-header nav app-mode">
        <div className="site-header-inner">
          <a className="skip-link" href="#top">Skip to content</a>
          <Brand />
          <nav className="site-nav product-nav" aria-label="Primary navigation">
            <Link to="/" className={assistantActive ? "active" : ""} aria-current={assistantActive ? "page" : undefined}>
              <MessageSquare size={20} /><span>Assistant</span>
            </Link>
            <NavLink to="/workspace"><Layers3 size={20} /><span>Workspace</span></NavLink>
            <NavLink to="/results"><ChartNoAxesColumnIncreasing size={20} strokeWidth={3} /><span>Results</span></NavLink>
            <NavLink to="/history"><History size={20} /><span>History</span></NavLink>
          </nav>
          <div className="system-panel">
            <span className={`indicator system-status is-${service}`} role="status">{systemLabel}</span>
            <KeySoundControl />
            {user && (
              <details className="account-menu">
                <summary className="workspace-utility-btn nav-account-btn" aria-label="Account menu">
                  <span className="account-initials" aria-hidden="true">
                    {(user.name || user.email).slice(0, 2).toUpperCase()}
                  </span>
                  <span className="account-summary-name">{user.name || user.email.split("@")[0]}</span>
                </summary>
                <div className="account-dropdown" role="menu">
                  <div className="account-dropdown-head">
                    <strong>{user.name || "DecisionLab user"}</strong>
                    <span>{user.email}</span>
                    <small>{user.provider === "google" ? "Google Sign-In" : user.provider === "cognito" ? "Cognito account" : "Local dev session"}</small>
                  </div>
                  <Link role="menuitem" to="/account" className="account-dropdown-item">
                    Account settings
                  </Link>
                  <button
                    type="button"
                    role="menuitem"
                    className="account-dropdown-item is-danger"
                    onClick={() => {
                      signOut();
                      dispatch({ type: "RESET_DRAFT" });
                      navigate("/login");
                    }}
                  >
                    Sign out
                  </button>
                </div>
              </details>
            )}
          </div>
        </div>
      </header>
      )}
      <main id="top" className={showMainChrome ? "workspace-main" : "dl1-auth-main"}>
        {pendingRecovery && (
          <div className="draft-recovery-banner" role="region" aria-label="Draft recovery">
            <div>
              <strong>Unsaved draft found</strong>
              <span>
                {pendingRecovery.draft.title || "Untitled decision"} · last edited{" "}
                {new Date(pendingRecovery.saved_at).toLocaleString()}
              </span>
            </div>
            <div className="draft-recovery-actions">
              <button
                type="button"
                className="continue-control"
                onClick={() => {
                  restoreRecoveredDraft(pendingRecovery.draft_id);
                  navigate("/workspace");
                }}
              >
                Restore Draft
              </button>
              <button
                type="button"
                className="workspace-utility-btn"
                onClick={() => discardRecoveredDraft(pendingRecovery.draft_id)}
              >
                Discard Draft
              </button>
              {pendingRecovery.saved_snapshot && (
                <button
                  type="button"
                  className="workspace-utility-btn"
                  onClick={() => {
                    continueWithSavedVersion();
                    navigate("/history");
                  }}
                >
                  Continue with Saved Version
                </button>
              )}
            </div>
          </div>
        )}
        {draftStatus !== "idle" && <div className="draft-status-bar">
          <DraftStatusPill status={draftStatus} error={draftError} />
        </div>}
        <ErrorBoundary resetKey={location.pathname}>
          {restoringAuth ? (
            <section className="auth-shell" aria-label="Restoring session">
              <div className="auth-card auth-loading">
                <div className="crt">
                  <p className="eyebrow">System check</p>
                  <p>Verifying access session…</p>
                </div>
              </div>
            </section>
          ) : requireLogin ? (
            <LoginPage />
          ) : (
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/verify-email" element={<VerifyEmailPage />} />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            <Route path="/reset-password" element={<ResetPasswordPage />} />
            <Route path="/auth/callback" element={<OAuthCallbackPage />} />
            <Route path="/account" element={<AccountSettingsPage />} />
            <Route path="/" element={assistantElement} />
            <Route
              path="/workspace"
              element={
                <WorkspacePage
                  draft={draft}
                  setDraft={setDraft}
                  scoringKey={scoringKey}
                  isApproved={isApproved}
                  isResultsOutdated={isResultsOutdated}
                  isDirty={isDirty}
                  savedSnapshot={savedSnapshot}
                  onApproved={(rev) => dispatch({ type: "SET_APPROVED", revision: rev })}
                  onResults={(res, fps, rev) =>
                    dispatch({ type: "SET_RESULTS", scoreResult: res, flipPoints: fps, revision: rev })
                  }
                  onSaved={(decision_id, revision, created_at, updated_at) =>
                    dispatch({ type: "MARK_SAVED", decision_id, revision, created_at, updated_at })
                  }
                  onLoadExample={startExample}
                  onResetDraft={resetDraft}
                  onApplyTemplate={(templateDraft) =>
                    dispatch({ type: "APPLY_TEMPLATE", draft: templateDraft })
                  }
                />
              }
            />
            <Route
              path="/results"
              element={
                <ResultsPage
                  draft={draft}
                  scoreResult={scoreResult}
                  flipPoints={flipPoints}
                  isHistorical={isHistorical}
                  isResultsOutdated={isResultsOutdated}
                  isApproved={isApproved}
                  savedSnapshot={savedSnapshot}
                  onSaved={(decision_id, revision, created_at, updated_at) =>
                    dispatch({ type: "MARK_SAVED", decision_id, revision, created_at, updated_at })
                  }
                />
              }
            />
            <Route path="/assistant" element={assistantElement} />
            <Route
              path="/history"
              element={
                <HistoryPage
                  isDirty={isDirty}
                  onLoadSaved={(payload) => dispatch({ type: "LOAD_SAVED", payload })}
                />
              }
            />
            <Route path="/about" element={<AboutPage />} />
            <Route path="/how-it-works" element={<HowItWorksPage />} />
            <Route path="/faq" element={<FaqPage />} />
            <Route path="/privacy" element={<PrivacyPolicyPage />} />
            <Route path="/terms" element={<TermsPage />} />
            <Route path="/contact" element={<ContactPage />} />
            <Route path="/ai-usage-policy" element={<AiUsagePolicyPage />} />
            <Route path="/error" element={<ErrorSupportPage />} />
            <Route path="*" element={<NotFoundSupportPage />} />
          </Routes>
          )}
        </ErrorBoundary>
      </main>
      <SiteFooter />
    </>
  );
}

function ScopedAppShell() {
  const { user } = useAuth();
  return (
    <DecisionProvider key={user?.user_id || "anonymous"}>
      <AppShell />
    </DecisionProvider>
  );
}

function App() {
  return (
    <AuthProvider>
      <ScopedAppShell />
    </AuthProvider>
  );
}

export default App;
