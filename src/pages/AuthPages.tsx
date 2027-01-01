import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Eye, EyeOff, Lock, Mail, User } from "lucide-react";
import { apiRequest } from "../api";
import { isSafeReturnPath, maskEmail, useAuth } from "../auth";
import {
  AuthHardwareShell,
  type ConnectionState,
} from "../components/auth/AuthHardwareShell";
import { AuthMechanicalButton } from "../components/auth/AuthMechanicalButton";

/** Official multicolor Google "G" mark. */
function GoogleGLogo() {
  return (
    <svg
      className="dl1-google-g"
      viewBox="0 0 24 24"
      width="20"
      height="20"
      aria-hidden="true"
    >
      <path
        fill="#4285F4"
        d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v3h3.86c2.26-2.09 3.56-5.17 3.56-8.82z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.09C3.26 21.3 7.31 24 12 24z"
      />
      <path
        fill="#FBBC05"
        d="M5.27 14.29c-.25-.72-.38-1.49-.38-2.29s.14-1.57.38-2.29V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.98-3.09z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96z"
      />
    </svg>
  );
}

/** Checks actual backend availability without fabricating an online state. */
function useBackendConnectionStatus(): ConnectionState {
  const [status, setStatus] = useState<ConnectionState>("checking");
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<{ ok?: boolean }>("/api/status", {
      signal: controller.signal,
      skipAuth: true,
      maxRetries: 0,
      timeoutMs: 4000,
    })
      .then(() => {
        if (!controller.signal.aborted) setStatus("online");
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus("offline");
      });
    return () => controller.abort();
  }, []);
  return status;
}

function RecessedInput({
  id,
  label,
  type,
  value,
  onChange,
  placeholder,
  autoComplete,
  icon,
  inputMode,
  maxLength,
  required = true,
  rightSlot,
}: {
  id: string;
  label: string;
  type: string;
  value: string;
  onChange: (val: string) => void;
  placeholder: string;
  autoComplete?: string;
  icon?: React.ReactNode;
  inputMode?: React.HTMLAttributes<HTMLInputElement>["inputMode"];
  maxLength?: number;
  required?: boolean;
  rightSlot?: React.ReactNode;
}) {
  return (
    <div className="dl1-field">
      <label htmlFor={id} className="dl1-sr-only">
        {label}
      </label>
      <div className={`dl1-input-wrap${rightSlot ? " has-right" : ""}`}>
        {icon && (
          <span className="dl1-input-icon" aria-hidden="true">
            {icon}
          </span>
        )}
        <input
          id={id}
          type={type}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          autoComplete={autoComplete}
          inputMode={inputMode}
          maxLength={maxLength}
          required={required}
        />
        {rightSlot}
      </div>
    </div>
  );
}

function RecessedPasswordField({
  id,
  label,
  value,
  onChange,
  autoComplete,
  placeholder = "Password",
}: {
  id: string;
  label: string;
  value: string;
  onChange: (val: string) => void;
  autoComplete: string;
  placeholder?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <RecessedInput
      id={id}
      label={label}
      type={visible ? "text" : "password"}
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      autoComplete={autoComplete}
      icon={<Lock size={18} strokeWidth={1.8} />}
      rightSlot={
        <button
          type="button"
          className="dl1-pw-toggle"
          onClick={() => setVisible((v) => !v)}
          aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
          aria-pressed={visible}
        >
          {visible ? (
            <EyeOff size={19} strokeWidth={1.8} aria-hidden="true" />
          ) : (
            <Eye size={19} strokeWidth={1.8} aria-hidden="true" />
          )}
        </button>
      }
    />
  );
}

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const conn = useBackendConnectionStatus();
  const { signIn, signInWithGoogle, loading, error, sessionExpired, clearError } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [localError, setLocalError] = useState("");
  const [needsVerifyEmail, setNeedsVerifyEmail] = useState("");

  const returnTo = isSafeReturnPath(
    (location.state as { from?: string } | null)?.from ||
      new URLSearchParams(location.search).get("returnTo"),
  );

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (loading) return;
    clearError();
    setLocalError("");
    setNeedsVerifyEmail("");
    if (!email.trim() || !password) {
      setLocalError("Enter both your email address and password.");
      return;
    }
    const res = await signIn(email, password);
    if (res.ok) {
      navigate(returnTo, { replace: true });
      return;
    }
    if (res.needsVerification && res.email) {
      setNeedsVerifyEmail(res.email);
    }
    setLocalError(res.message);
  };

  const hasError = Boolean(localError || error);

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={hasError ? "red" : loading ? "green" : "amber"}
      panelLabel="ACCESS TERMINAL"
      heading="Welcome back"
    >
      {sessionExpired && (
        <div className="dl1-alert is-warn" role="status">
          Your session expired. Please sign in again.
        </div>
      )}
      {hasError && (
        <div className="dl1-alert is-error" role="alert">
          {localError || error}
          {needsVerifyEmail && (
            <>
              {" "}
              <Link to="/verify-email">Verify account</Link>
            </>
          )}
        </div>
      )}

      <AuthMechanicalButton
        variant="ivory"
        disabled={loading}
        onClick={() => void signInWithGoogle(returnTo)}
        className="dl1-google-btn"
      >
        <GoogleGLogo />
        <span>Continue with Google</span>
      </AuthMechanicalButton>

      <div className="dl1-divider" role="separator">
        <span>or</span>
      </div>

      <form onSubmit={handleSubmit} className="dl1-form" noValidate>
        <RecessedInput
          id="login-email"
          label="Email address"
          type="email"
          autoComplete="email"
          value={email}
          onChange={setEmail}
          placeholder="Email"
          icon={<Mail size={18} strokeWidth={1.8} />}
        />
        <RecessedPasswordField
          id="login-password"
          label="Password"
          value={password}
          onChange={setPassword}
          autoComplete="current-password"
          placeholder="Password"
        />

        <div className="dl1-forgot-row">
          <Link to="/forgot-password">Forgot password?</Link>
        </div>

        <AuthMechanicalButton
          type="submit"
          variant="primary"
          disabled={loading}
          className="dl1-submit-btn"
        >
          <span>{loading ? "Signing in…" : "Sign in"}</span>
          {!loading && <ArrowRight size={19} strokeWidth={2.2} aria-hidden="true" />}
        </AuthMechanicalButton>
      </form>

      <p className="dl1-switch-line">
        New to DecisionLab? <Link to="/register">Create account</Link>
      </p>
    </AuthHardwareShell>
  );
}

export function RegisterPage() {
  const navigate = useNavigate();
  const conn = useBackendConnectionStatus();
  const { register, error, clearError } = useAuth();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [message, setMessage] = useState("");
  const [localError, setLocalError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    clearError();
    setLocalError("");
    setMessage("");
    if (!email.trim() || !password || !confirmPassword) {
      setLocalError("All required fields must be completed.");
      return;
    }
    if (password.length < 8) {
      setLocalError("Password must be at least 8 characters.");
      return;
    }
    if (password !== confirmPassword) {
      setLocalError("Passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await register(email, password, fullName);
      if (res.ok) {
        setMessage(res.message);
        if (res.needsVerification) {
          navigate("/verify-email", { replace: true });
        }
      } else {
        setLocalError(res.message);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const hasError = Boolean(localError || error);

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={hasError ? "red" : submitting ? "green" : "amber"}
      panelLabel="ACCESS TERMINAL"
      heading="Create account"
    >
      {hasError && (
        <div className="dl1-alert is-error" role="alert">
          {localError || error}
        </div>
      )}
      {message && (
        <div className="dl1-alert is-ok" role="status">
          {message}
        </div>
      )}
      <form onSubmit={handleSubmit} className="dl1-form" noValidate>
        <RecessedInput
          id="register-name"
          label="Full name (optional)"
          type="text"
          autoComplete="name"
          value={fullName}
          onChange={setFullName}
          placeholder="Full name (optional)"
          required={false}
          icon={<User size={18} strokeWidth={1.8} />}
        />
        <RecessedInput
          id="register-email"
          label="Email address"
          type="email"
          autoComplete="email"
          value={email}
          onChange={setEmail}
          placeholder="Email"
          icon={<Mail size={18} strokeWidth={1.8} />}
        />
        <RecessedPasswordField
          id="register-password"
          label="Password"
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          placeholder="Password (min 8 chars)"
        />
        <RecessedPasswordField
          id="register-confirm"
          label="Confirm password"
          value={confirmPassword}
          onChange={setConfirmPassword}
          autoComplete="new-password"
          placeholder="Confirm password"
        />
        <p className="dl1-hint">
          Use at least 8 characters with upper, lower, number, and symbol.
        </p>
        <AuthMechanicalButton
          type="submit"
          variant="primary"
          disabled={submitting}
          className="dl1-submit-btn"
        >
          <span>{submitting ? "Creating…" : "Create account"}</span>
          {!submitting && <ArrowRight size={19} strokeWidth={2.2} aria-hidden="true" />}
        </AuthMechanicalButton>
      </form>
      <p className="dl1-switch-line">
        Already have an account? <Link to="/login">Sign in</Link>
      </p>
    </AuthHardwareShell>
  );
}

export function VerifyEmailPage() {
  const navigate = useNavigate();
  const conn = useBackendConnectionStatus();
  const { pendingVerificationEmail, confirmEmail, resendVerificationCode, clearError } = useAuth();
  const [email, setEmail] = useState(pendingVerificationEmail);
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  const [localError, setLocalError] = useState("");
  const [busy, setBusy] = useState(false);

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    clearError();
    setLocalError("");
    setMessage("");
    setBusy(true);
    try {
      const res = await confirmEmail(email, code);
      if (res.ok) {
        setMessage(res.message);
        setTimeout(() => navigate("/login", { replace: true }), 800);
      } else {
        setLocalError(res.message);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleResend = async () => {
    if (busy) return;
    clearError();
    setLocalError("");
    setMessage("");
    setBusy(true);
    try {
      const res = await resendVerificationCode(email);
      if (res.ok) setMessage(res.message);
      else setLocalError(res.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={localError ? "red" : busy ? "green" : "amber"}
      panelLabel="VERIFY ACCOUNT"
      heading="Verify email"
      subtitle={
        pendingVerificationEmail
          ? `Enter the code sent to ${maskEmail(pendingVerificationEmail)}.`
          : "Enter your email and the verification code from your inbox."
      }
    >
      {localError && (
        <div className="dl1-alert is-error" role="alert">
          {localError}
        </div>
      )}
      {message && (
        <div className="dl1-alert is-ok" role="status">
          {message}
        </div>
      )}
      <form onSubmit={handleVerify} className="dl1-form" noValidate>
        <RecessedInput
          id="verify-email"
          label="Email address"
          type="email"
          autoComplete="email"
          value={email}
          onChange={setEmail}
          placeholder="Email"
          icon={<Mail size={18} strokeWidth={1.8} />}
        />
        <RecessedInput
          id="verify-code"
          label="Verification code"
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          value={code}
          onChange={(v) => setCode(v.replace(/\s+/g, ""))}
          placeholder="123456"
          maxLength={10}
        />
        <AuthMechanicalButton
          type="submit"
          variant="primary"
          disabled={busy}
          className="dl1-submit-btn"
        >
          <span>{busy ? "Verifying…" : "Verify code"}</span>
        </AuthMechanicalButton>
        <AuthMechanicalButton
          variant="ivory"
          disabled={busy}
          onClick={() => void handleResend()}
          className="dl1-google-btn"
        >
          <span>Resend code</span>
        </AuthMechanicalButton>
      </form>
      <p className="dl1-switch-line">
        <Link to="/login">Back to sign in</Link>
      </p>
    </AuthHardwareShell>
  );
}

export function ForgotPasswordPage() {
  const conn = useBackendConnectionStatus();
  const { requestPasswordReset } = useAuth();
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const [localError, setLocalError] = useState("");
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setLocalError("");
    setMessage("");
    setBusy(true);
    try {
      const res = await requestPasswordReset(email);
      if (res.ok) setMessage(res.message);
      else setLocalError(res.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={localError ? "red" : busy ? "green" : "amber"}
      panelLabel="ACCESS TERMINAL"
      heading="Reset password"
      subtitle="Request a password reset code for your account."
    >
      {localError && (
        <div className="dl1-alert is-error" role="alert">
          {localError}
        </div>
      )}
      {message && (
        <div className="dl1-alert is-ok" role="status">
          {message}
        </div>
      )}
      <form onSubmit={handleSubmit} className="dl1-form" noValidate>
        <RecessedInput
          id="forgot-email"
          label="Email address"
          type="email"
          autoComplete="email"
          value={email}
          onChange={setEmail}
          placeholder="Email"
          icon={<Mail size={18} strokeWidth={1.8} />}
        />
        <AuthMechanicalButton
          type="submit"
          variant="primary"
          disabled={busy}
          className="dl1-submit-btn"
        >
          <span>{busy ? "Sending…" : "Send reset code"}</span>
          {!busy && <ArrowRight size={19} strokeWidth={2.2} aria-hidden="true" />}
        </AuthMechanicalButton>
      </form>
      <p className="dl1-switch-line">
        <Link to="/reset-password">Have a reset code?</Link> ·{" "}
        <Link to="/login">Back to sign in</Link>
      </p>
    </AuthHardwareShell>
  );
}

export function ResetPasswordPage() {
  const navigate = useNavigate();
  const conn = useBackendConnectionStatus();
  const { confirmPasswordReset } = useAuth();
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [message, setMessage] = useState("");
  const [localError, setLocalError] = useState("");
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setLocalError("");
    setMessage("");
    if (newPassword.length < 8) {
      setLocalError("New password must be at least 8 characters.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setLocalError("Passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      const res = await confirmPasswordReset(email, code, newPassword);
      if (res.ok) {
        setMessage(res.message);
        setTimeout(() => navigate("/login", { replace: true }), 800);
      } else {
        setLocalError(res.message);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={localError ? "red" : busy ? "green" : "amber"}
      panelLabel="RESET ACCESS"
      heading="Reset password"
      subtitle="Enter your reset code and choose a new password."
    >
      {localError && (
        <div className="dl1-alert is-error" role="alert">
          {localError}
        </div>
      )}
      {message && (
        <div className="dl1-alert is-ok" role="status">
          {message}
        </div>
      )}
      <form onSubmit={handleSubmit} className="dl1-form" noValidate>
        <RecessedInput
          id="reset-email"
          label="Email address"
          type="email"
          autoComplete="email"
          value={email}
          onChange={setEmail}
          placeholder="Email"
          icon={<Mail size={18} strokeWidth={1.8} />}
        />
        <RecessedInput
          id="reset-code"
          label="Reset code"
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          value={code}
          onChange={(v) => setCode(v.replace(/\s+/g, ""))}
          placeholder="Reset code"
        />
        <RecessedPasswordField
          id="reset-new-password"
          label="New password"
          value={newPassword}
          onChange={setNewPassword}
          autoComplete="new-password"
          placeholder="New password"
        />
        <RecessedPasswordField
          id="reset-confirm-password"
          label="Confirm new password"
          value={confirmPassword}
          onChange={setConfirmPassword}
          autoComplete="new-password"
          placeholder="Confirm new password"
        />
        <AuthMechanicalButton
          type="submit"
          variant="primary"
          disabled={busy}
          className="dl1-submit-btn"
        >
          <span>{busy ? "Updating…" : "Update password"}</span>
        </AuthMechanicalButton>
      </form>
      <p className="dl1-switch-line">
        <Link to="/login">Back to sign in</Link>
      </p>
    </AuthHardwareShell>
  );
}

export function OAuthCallbackPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const conn = useBackendConnectionStatus();
  const { completeOAuthCallback } = useAuth();
  const [status, setStatus] = useState<"working" | "error">("working");
  const [message, setMessage] = useState("Completing Google sign-in…");

  useEffect(() => {
    let active = true;
    completeOAuthCallback(location.search).then((res) => {
      if (!active) return;
      if (res.ok) {
        navigate(res.returnTo || "/", { replace: true });
      } else {
        setStatus("error");
        setMessage(res.message);
      }
    });
    return () => {
      active = false;
    };
  }, [completeOAuthCallback, location.search, navigate]);

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={status === "error" ? "red" : "green"}
      panelLabel="ACCESS TERMINAL"
      heading={status === "working" ? "Signing you in" : "Sign-in failed"}
      subtitle={status === "working" ? message : "Please try signing in again."}
    >
      {status === "error" && (
        <>
          <div className="dl1-alert is-error" role="alert">
            {message}
          </div>
          <p className="dl1-switch-line">
            <Link to="/login">Return to sign in</Link>
          </p>
        </>
      )}
    </AuthHardwareShell>
  );
}

export function AccountSettingsPage() {
  const navigate = useNavigate();
  const conn = useBackendConnectionStatus();
  const { user, changePassword, signOut } = useAuth();
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [message, setMessage] = useState("");
  const [localError, setLocalError] = useState("");
  const [busy, setBusy] = useState(false);

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setLocalError("");
    setMessage("");
    if (!oldPassword || newPassword.length < 8) {
      setLocalError("Enter your current password and a new password (min 8 characters).");
      return;
    }
    setBusy(true);
    try {
      const res = await changePassword(oldPassword, newPassword);
      if (res.ok) {
        setMessage(res.message);
        setOldPassword("");
        setNewPassword("");
      } else {
        setLocalError(res.message);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthHardwareShell
      status={conn}
      ledTone={localError ? "red" : "green"}
      panelLabel="ACCOUNT PANEL"
      heading={user?.name || "Account settings"}
      subtitle={user ? user.email : "Local anonymous session"}
    >
      <div className="dl1-account-meta">
        <span>
          Provider: <strong>{user?.provider ?? "anonymous"}</strong>
        </span>
        <span>
          Status: <strong>{user ? "Authenticated" : "Local session"}</strong>
        </span>
      </div>
      {user?.provider === "cognito" && (
        <form onSubmit={handlePasswordChange} className="dl1-form" noValidate>
          {localError && (
            <div className="dl1-alert is-error" role="alert">
              {localError}
            </div>
          )}
          {message && (
            <div className="dl1-alert is-ok" role="status">
              {message}
            </div>
          )}
          <RecessedPasswordField
            id="acc-old-pw"
            label="Current password"
            value={oldPassword}
            onChange={setOldPassword}
            autoComplete="current-password"
            placeholder="Current password"
          />
          <RecessedPasswordField
            id="acc-new-pw"
            label="New password"
            value={newPassword}
            onChange={setNewPassword}
            autoComplete="new-password"
            placeholder="New password"
          />
          <AuthMechanicalButton
            type="submit"
            variant="primary"
            disabled={busy}
            className="dl1-submit-btn"
          >
            <span>{busy ? "Updating…" : "Change password"}</span>
          </AuthMechanicalButton>
        </form>
      )}
      <div className="dl1-account-actions">
        <AuthMechanicalButton
          variant="ivory"
          onClick={() => {
            signOut();
            navigate("/login", { replace: true });
          }}
        >
          Sign out
        </AuthMechanicalButton>
        <p className="dl1-switch-line">
          <Link to="/workspace">Back to Workspace</Link>
        </p>
      </div>
    </AuthHardwareShell>
  );
}
