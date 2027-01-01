import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  createCognitoAuth,
  decodeJWT,
  sessionStorageAdapter,
} from "amazon-cognito-identity-js";
import { configureApiAuth } from "./api";

export type AuthUser = {
  user_id: string;
  email: string;
  name?: string;
  provider: "cognito" | "google" | "local";
};

export type AuthConfig = {
  enabled: boolean;
  region: string;
  userPoolId: string;
  clientId: string;
  domain: string;
  redirectUri: string;
  logoutUri: string;
};

type OAuthTokens = {
  access_token: string;
  id_token?: string;
  refresh_token?: string;
  expires_at: number;
};

type AuthActionResult = {
  ok: boolean;
  message: string;
  code?: string;
  needsVerification?: boolean;
  email?: string;
};

const OAUTH_STATE_KEY = "decisionlab.oauth.state";
const OAUTH_VERIFIER_KEY = "decisionlab.oauth.pkce_verifier";
const OAUTH_RETURN_KEY = "decisionlab.oauth.return_to";
const OAUTH_TOKENS_KEY = "decisionlab.oauth.tokens";
const PENDING_EMAIL_KEY = "decisionlab.auth.pending_email";

function base64UrlEncode(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function randomBase64Url(byteLength = 32): string {
  const buf = new Uint8Array(byteLength);
  crypto.getRandomValues(buf);
  return base64UrlEncode(buf);
}

async function computeCodeChallenge(verifier: string): Promise<string> {
  const data = new TextEncoder().encode(verifier);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return base64UrlEncode(new Uint8Array(digest));
}

function safeDecodeJwt(token: string): Record<string, unknown> | null {
  try {
    const decoded = decodeJWT(token);
    return (decoded?.payload as Record<string, unknown>) ?? null;
  } catch {
    return null;
  }
}

export function maskEmail(email: string): string {
  const [local, domain] = email.split("@");
  if (!local || !domain) return email;
  if (local.length <= 2) return `${local[0] ?? "*"}*@${domain}`;
  return `${local[0]}${"*".repeat(Math.min(5, local.length - 2))}${local[local.length - 1]}@${domain}`;
}

export function isSafeReturnPath(path: string | null | undefined): string {
  if (!path || !path.startsWith("/") || path.startsWith("//")) return "/";
  if (
    [
      "/login",
      "/register",
      "/verify-email",
      "/forgot-password",
      "/reset-password",
      "/auth/callback",
    ].includes(path)
  ) {
    return "/";
  }
  return path;
}

export function readAuthConfig(): AuthConfig {
  const env =
    (import.meta as unknown as { env?: Record<string, string | undefined> }).env ?? {};
  const enabled = String(env.VITE_AUTH_ENABLED ?? "").toLowerCase() === "true";
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  return {
    enabled,
    region: (env.VITE_AWS_REGION ?? "").trim(),
    userPoolId: (env.VITE_COGNITO_USER_POOL_ID ?? "").trim(),
    clientId: (env.VITE_COGNITO_CLIENT_ID ?? "").trim(),
    domain: (env.VITE_COGNITO_DOMAIN ?? "")
      .trim()
      .replace(/^https?:\/\//i, "")
      .replace(/\/+$/, ""),
    redirectUri:
      (env.VITE_OAUTH_REDIRECT_URI ?? "").trim() ||
      (origin ? `${origin}/auth/callback` : ""),
    logoutUri:
      (env.VITE_OAUTH_LOGOUT_URI ?? "").trim() ||
      (origin ? `${origin}/login` : ""),
  };
}

function mapCognitoError(err: unknown): { code: string; message: string } {
  const e = err as { code?: string; name?: string; message?: string };
  const code = e?.code || e?.name || "AuthError";
  switch (code) {
    case "NotAuthorizedException":
      return { code, message: "Incorrect email or password." };
    case "UserNotConfirmedException":
      return {
        code,
        message: "Please verify your email address before signing in.",
      };
    case "UsernameExistsException":
      return { code, message: "An account with this email already exists." };
    case "InvalidPasswordException":
      return {
        code,
        message: "Password does not meet the security requirements.",
      };
    case "CodeMismatchException":
      return {
        code,
        message: "Invalid verification code. Please check and try again.",
      };
    case "ExpiredCodeException":
      return {
        code,
        message: "That code has expired. Request a new code.",
      };
    case "LimitExceededException":
    case "TooManyRequestsException":
      return {
        code,
        message: "Too many attempts. Wait a moment and try again.",
      };
    case "InvalidParameterException":
      return {
        code,
        message: e?.message || "Check your inputs and try again.",
      };
    default:
      return {
        code,
        message: e?.message || "Authentication could not be completed.",
      };
  }
}

function saveOAuthTokens(tokens: OAuthTokens | null): void {
  try {
    if (!tokens) sessionStorage.removeItem(OAUTH_TOKENS_KEY);
    else sessionStorage.setItem(OAUTH_TOKENS_KEY, JSON.stringify(tokens));
  } catch {
    // Ignore storage issues.
  }
}

function loadOAuthTokens(): OAuthTokens | null {
  try {
    const raw = sessionStorage.getItem(OAUTH_TOKENS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<OAuthTokens>;
    if (!parsed.access_token || typeof parsed.expires_at !== "number") return null;
    return parsed as OAuthTokens;
  } catch {
    return null;
  }
}

function userFromOAuthTokens(tokens: OAuthTokens): AuthUser | null {
  const idClaims = tokens.id_token ? safeDecodeJwt(tokens.id_token) : null;
  const accessClaims = safeDecodeJwt(tokens.access_token);
  const sub = String(idClaims?.sub || accessClaims?.sub || "").trim();
  const email = String(idClaims?.email || accessClaims?.username || "").trim();
  if (!sub) return null;
  const name = typeof idClaims?.name === "string" ? idClaims.name : undefined;
  return { user_id: sub, email: email || sub, name, provider: "google" };
}

type AuthContextValue = {
  user: AuthUser | null;
  authEnabled: boolean;
  configured: boolean;
  authReady: boolean;
  sessionExpired: boolean;
  loading: boolean;
  error: string | null;
  pendingVerificationEmail: string;
  setPendingVerificationEmail: (email: string) => void;
  signIn: (email: string, password: string) => Promise<AuthActionResult>;
  register: (
    email: string,
    password: string,
    fullName?: string,
  ) => Promise<AuthActionResult>;
  confirmEmail: (email: string, code: string) => Promise<AuthActionResult>;
  resendVerificationCode: (email: string) => Promise<AuthActionResult>;
  requestPasswordReset: (email: string) => Promise<AuthActionResult>;
  confirmPasswordReset: (
    email: string,
    code: string,
    newPassword: string,
  ) => Promise<AuthActionResult>;
  changePassword: (
    oldPassword: string,
    newPassword: string,
  ) => Promise<AuthActionResult>;
  signInWithGoogle: (returnTo?: string) => Promise<void>;
  completeOAuthCallback: (
    search: string,
  ) => Promise<AuthActionResult & { returnTo?: string }>;
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>;
  signOut: () => void;
  clearError: () => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const config = useMemo(() => readAuthConfig(), []);
  const configured = Boolean(
    config.region && config.userPoolId && config.clientId,
  );
  const cognito = useMemo(() => {
    if (!configured) return null;
    return createCognitoAuth({
      region: config.region,
      userPoolId: config.userPoolId,
      clientId: config.clientId,
      tokenStorage: sessionStorageAdapter,
      tokenRefreshThreshold: 60,
    });
  }, [configured, config.region, config.userPoolId, config.clientId]);

  const [user, setUser] = useState<AuthUser | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingVerificationEmail, setPendingEmailState] = useState<string>(
    () => {
      try {
        return sessionStorage.getItem(PENDING_EMAIL_KEY) || "";
      } catch {
        return "";
      }
    },
  );

  const refreshInFlightRef = useRef<Promise<string | null> | null>(null);
  const oauthTokensRef = useRef<OAuthTokens | null>(null);
  const oauthCallbackRef = useRef<{
    search: string;
    promise: Promise<AuthActionResult & { returnTo?: string }>;
  } | null>(null);

  const setPendingVerificationEmail = useCallback((email: string) => {
    const clean = email.trim().toLowerCase();
    setPendingEmailState(clean);
    try {
      if (clean) sessionStorage.setItem(PENDING_EMAIL_KEY, clean);
      else sessionStorage.removeItem(PENDING_EMAIL_KEY);
    } catch {
      // Ignore storage issues.
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);

  const clearSessionState = useCallback(() => {
    oauthTokensRef.current = null;
    oauthCallbackRef.current = null;
    saveOAuthTokens(null);
    setUser(null);
    setError(null);
    try {
      sessionStorage.removeItem(OAUTH_STATE_KEY);
      sessionStorage.removeItem(OAUTH_VERIFIER_KEY);
      sessionStorage.removeItem(OAUTH_RETURN_KEY);
      sessionStorage.removeItem(PENDING_EMAIL_KEY);
    } catch {
      // Ignore storage errors.
    }
  }, []);

  const refreshOAuthToken = useCallback(
    async (refreshToken: string): Promise<string | null> => {
      if (!config.domain || !config.clientId) return null;
      const body = new URLSearchParams({
        grant_type: "refresh_token",
        client_id: config.clientId,
        refresh_token: refreshToken,
      });
      const resp = await fetch(`https://${config.domain}/oauth2/token`, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString(),
      });
      if (!resp.ok) return null;
      const data = (await resp.json()) as {
        access_token?: string;
        id_token?: string;
        expires_in?: number;
      };
      if (!data.access_token) return null;
      const next: OAuthTokens = {
        access_token: data.access_token,
        id_token: data.id_token || oauthTokensRef.current?.id_token,
        refresh_token: refreshToken,
        expires_at:
          Date.now() + Math.max(60, Number(data.expires_in ?? 3600)) * 1000,
      };
      oauthTokensRef.current = next;
      saveOAuthTokens(next);
      return next.access_token;
    },
    [config.domain, config.clientId],
  );

  const getAccessToken = useCallback(
    async (forceRefresh = false): Promise<string | null> => {
      if (!config.enabled) return null;
      if (refreshInFlightRef.current) {
        return refreshInFlightRef.current;
      }

      const work = (async (): Promise<string | null> => {
        const oauth = oauthTokensRef.current || loadOAuthTokens();
        if (oauth) {
          oauthTokensRef.current = oauth;
          if (!forceRefresh && oauth.expires_at - Date.now() > 30_000) {
            return oauth.access_token;
          }
          if (oauth.refresh_token) {
            const renewed = await refreshOAuthToken(oauth.refresh_token);
            if (renewed) return renewed;
          }
          clearSessionState();
          return null;
        }

        if (!cognito) return null;
        try {
          const session = await cognito.fetchAuthSession({ forceRefresh });
          return session.tokens?.accessToken?.toString() ?? null;
        } catch {
          return null;
        }
      })();

      refreshInFlightRef.current = work;
      try {
        return await work;
      } finally {
        refreshInFlightRef.current = null;
      }
    },
    [config.enabled, cognito, refreshOAuthToken, clearSessionState],
  );

  useEffect(() => {
    configureApiAuth({
      getAccessToken: config.enabled ? getAccessToken : null,
      onSessionExpired: () => {
        clearSessionState();
        setSessionExpired(true);
      },
    });
    return () =>
      configureApiAuth({ getAccessToken: null, onSessionExpired: null });
  }, [config.enabled, getAccessToken, clearSessionState]);

  useEffect(() => {
    let active = true;
    const restore = async () => {
      if (!config.enabled) {
        if (active) setAuthReady(true);
        return;
      }
      if (!configured) {
        if (active) {
          setError(
            "Authentication is enabled but Cognito configuration is incomplete.",
          );
          setAuthReady(true);
        }
        return;
      }
      try {
        const oauth = loadOAuthTokens();
        if (oauth) {
          oauthTokensRef.current = oauth;
          if (oauth.expires_at - Date.now() > 15_000) {
            const u = userFromOAuthTokens(oauth);
            if (u && active) {
              setUser(u);
              setAuthReady(true);
              return;
            }
          } else if (oauth.refresh_token) {
            const renewed = await refreshOAuthToken(oauth.refresh_token);
            if (renewed && oauthTokensRef.current) {
              const u = userFromOAuthTokens(oauthTokensRef.current);
              if (u && active) {
                setUser(u);
                setAuthReady(true);
                return;
              }
            }
          }
          saveOAuthTokens(null);
        }
        if (cognito) {
          const session = await cognito.fetchAuthSession().catch(() => null);
          const idToken = session?.tokens?.idToken;
          if (idToken && active) {
            const payload = idToken.payload as Record<string, unknown>;
            const sub = String(payload.sub || "");
            if (sub) {
              setUser({
                user_id: sub,
                email: String(payload.email || sub),
                name:
                  typeof payload.name === "string" ? payload.name : undefined,
                provider: "cognito",
              });
            }
          }
        }
      } finally {
        if (active) setAuthReady(true);
      }
    };
    void restore();
    return () => {
      active = false;
    };
  }, [config.enabled, configured, cognito, refreshOAuthToken]);

  const signIn = useCallback(
    async (email: string, password: string): Promise<AuthActionResult> => {
      setError(null);
      setSessionExpired(false);
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail || !password) {
        const message = "Enter both your email address and password.";
        setError(message);
        return { ok: false, message };
      }
      if (!config.enabled) {
        const env = (import.meta as unknown as { env?: { DEV?: boolean } }).env;
        if (!env?.DEV) {
          const message =
            "Authentication is not configured in this production environment.";
          setError(message);
          return { ok: false, message, code: "AUTH_NOT_CONFIGURED" };
        }
        setUser({
          user_id: `local-${cleanEmail}`,
          email: cleanEmail,
          provider: "local",
        });
        return { ok: true, message: "Signed in locally (development mode)." };
      }
      if (!cognito) {
        const message =
          "AWS Cognito authentication is not configured in this environment.";
        setError(message);
        return { ok: false, message, code: "AUTH_NOT_CONFIGURED" };
      }
      setLoading(true);
      try {
        const out = await cognito.signIn({
          username: cleanEmail,
          password,
        });
        if (!out.isSignedIn) {
          if (out.nextStep?.signInStep === "CONFIRM_SIGN_UP") {
            setPendingVerificationEmail(cleanEmail);
            const message =
              "Please verify your email address before signing in.";
            setError(message);
            return {
              ok: false,
              message,
              code: "UserNotConfirmedException",
              needsVerification: true,
              email: cleanEmail,
            };
          }
          const message =
            "Additional verification is required to complete sign-in.";
          setError(message);
          return {
            ok: false,
            message,
            code: String(out.nextStep?.signInStep || "CHALLENGE_REQUIRED"),
          };
        }
        const session = await cognito.fetchAuthSession();
        const payload = (session.tokens?.idToken?.payload ?? {}) as Record<
          string,
          unknown
        >;
        setUser({
          user_id: String(payload.sub || cleanEmail),
          email: String(payload.email || cleanEmail),
          name: typeof payload.name === "string" ? payload.name : undefined,
          provider: "cognito",
        });
        setPendingVerificationEmail("");
        return { ok: true, message: "Signed in." };
      } catch (err) {
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        if (mapped.code === "UserNotConfirmedException") {
          setPendingVerificationEmail(cleanEmail);
          return {
            ok: false,
            message: mapped.message,
            code: mapped.code,
            needsVerification: true,
            email: cleanEmail,
          };
        }
        return { ok: false, message: mapped.message, code: mapped.code };
      } finally {
        setLoading(false);
      }
    },
    [config.enabled, cognito, setPendingVerificationEmail],
  );

  const register = useCallback(
    async (
      email: string,
      password: string,
      fullName?: string,
    ): Promise<AuthActionResult> => {
      setError(null);
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail) {
        return { ok: false, message: "Email address is required." };
      }
      if (!cognito) {
        return {
          ok: false,
          code: "AUTH_NOT_CONFIGURED",
          message:
            "Account registration requires configured AWS Cognito User Pool settings.",
        };
      }
      try {
        const userAttributes: Record<string, string> = { email: cleanEmail };
        if (fullName?.trim()) userAttributes.name = fullName.trim();
        await cognito.signUp({
          username: cleanEmail,
          password,
          options: { userAttributes },
        });
        setPendingVerificationEmail(cleanEmail);
        return {
          ok: true,
          needsVerification: true,
          email: cleanEmail,
          message: "Verification code sent to your email address.",
        };
      } catch (err) {
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        return { ok: false, message: mapped.message, code: mapped.code };
      }
    },
    [cognito, setPendingVerificationEmail],
  );

  const confirmEmail = useCallback(
    async (email: string, code: string): Promise<AuthActionResult> => {
      setError(null);
      const cleanEmail = email.trim().toLowerCase();
      const cleanCode = code.trim();
      if (!cleanEmail || !cleanCode) {
        return {
          ok: false,
          message: "Enter both your email address and verification code.",
        };
      }
      if (!cognito) {
        return { ok: false, message: "AWS Cognito is not configured." };
      }
      try {
        await cognito.confirmSignUp({
          username: cleanEmail,
          confirmationCode: cleanCode,
        });
        setPendingVerificationEmail("");
        return { ok: true, message: "Email verified. You can now sign in." };
      } catch (err) {
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        return { ok: false, message: mapped.message, code: mapped.code };
      }
    },
    [cognito, setPendingVerificationEmail],
  );

  const resendVerificationCode = useCallback(
    async (email: string): Promise<AuthActionResult> => {
      setError(null);
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail) {
        return { ok: false, message: "Enter your email address first." };
      }
      if (!cognito) {
        return { ok: false, message: "AWS Cognito is not configured." };
      }
      try {
        await cognito.resendSignUpCode({ username: cleanEmail });
        return { ok: true, message: "A new verification code has been sent." };
      } catch (err) {
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        return { ok: false, message: mapped.message, code: mapped.code };
      }
    },
    [cognito],
  );

  const requestPasswordReset = useCallback(
    async (email: string): Promise<AuthActionResult> => {
      setError(null);
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail) {
        return { ok: false, message: "Enter your email address first." };
      }
      const genericMsg =
        "If an account exists for that email, reset instructions will be sent.";
      if (!cognito) {
        return { ok: true, message: genericMsg };
      }
      try {
        await cognito.resetPassword({ username: cleanEmail });
        return { ok: true, message: genericMsg, email: cleanEmail };
      } catch (err) {
        const code = (err as { code?: string; name?: string })?.code ||
          (err as { name?: string })?.name;
        if (code === "UserNotFoundException") {
          return { ok: true, message: genericMsg, email: cleanEmail };
        }
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        return { ok: false, message: mapped.message, code: mapped.code };
      }
    },
    [cognito],
  );

  const confirmPasswordReset = useCallback(
    async (
      email: string,
      code: string,
      newPassword: string,
    ): Promise<AuthActionResult> => {
      setError(null);
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail || !code.trim() || !newPassword) {
        return { ok: false, message: "All fields are required." };
      }
      if (!cognito) {
        return { ok: false, message: "AWS Cognito is not configured." };
      }
      try {
        await cognito.confirmResetPassword({
          username: cleanEmail,
          confirmationCode: code.trim(),
          newPassword,
        });
        return { ok: true, message: "Password updated. You can now sign in." };
      } catch (err) {
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        return { ok: false, message: mapped.message, code: mapped.code };
      }
    },
    [cognito],
  );

  const changePassword = useCallback(
    async (
      oldPassword: string,
      newPassword: string,
    ): Promise<AuthActionResult> => {
      setError(null);
      if (!cognito) {
        return {
          ok: false,
          message: "Password change requires a live Cognito account.",
        };
      }
      try {
        await cognito.updatePassword({ oldPassword, newPassword });
        return { ok: true, message: "Password changed successfully." };
      } catch (err) {
        const mapped = mapCognitoError(err);
        setError(mapped.message);
        return { ok: false, message: mapped.message, code: mapped.code };
      }
    },
    [cognito],
  );

  const signInWithGoogle = useCallback(
    async (returnTo = "/") => {
      setError(null);
      if (!config.domain || !config.clientId || !config.redirectUri) {
        setError(
          "Google Sign-In requires VITE_COGNITO_DOMAIN, VITE_COGNITO_CLIENT_ID, and redirect URI.",
        );
        return;
      }
      const state = randomBase64Url(24);
      const verifier = randomBase64Url(32);
      const challenge = await computeCodeChallenge(verifier);
      try {
        sessionStorage.setItem(OAUTH_STATE_KEY, state);
        sessionStorage.setItem(OAUTH_VERIFIER_KEY, verifier);
        sessionStorage.setItem(OAUTH_RETURN_KEY, isSafeReturnPath(returnTo));
      } catch {
        setError(
          "Could not initialize secure sign-in state in browser storage.",
        );
        return;
      }
      const url = new URL(`https://${config.domain}/oauth2/authorize`);
      url.searchParams.set("identity_provider", "Google");
      url.searchParams.set("redirect_uri", config.redirectUri);
      url.searchParams.set("response_type", "code");
      url.searchParams.set("client_id", config.clientId);
      url.searchParams.set("scope", "openid email profile");
      url.searchParams.set("state", state);
      url.searchParams.set("code_challenge", challenge);
      url.searchParams.set("code_challenge_method", "S256");
      window.location.assign(url.toString());
    },
    [config],
  );

  const completeOAuthCallback = useCallback(
    async (
      search: string,
    ): Promise<AuthActionResult & { returnTo?: string }> => {
      // Deduplicate React StrictMode double-effects for the exact same callback URL
      // so single-use PKCE state/verifier are not consumed twice.
      if (oauthCallbackRef.current && oauthCallbackRef.current.search === search) {
        return oauthCallbackRef.current.promise;
      }

      const work = (async (): Promise<AuthActionResult & { returnTo?: string }> => {
        const params = new URLSearchParams(search);
        const oauthError = params.get("error");
        if (oauthError) {
          const desc =
            params.get("error_description") || "Sign-in was cancelled or denied.";
          setError(desc);
          return { ok: false, code: oauthError, message: desc };
        }
        const code = params.get("code");
        const returnedState = params.get("state");
        let expectedState = "";
        let verifier = "";
        let returnTo = "/";
        try {
          expectedState = sessionStorage.getItem(OAUTH_STATE_KEY) || "";
          verifier = sessionStorage.getItem(OAUTH_VERIFIER_KEY) || "";
          returnTo = isSafeReturnPath(sessionStorage.getItem(OAUTH_RETURN_KEY));
          sessionStorage.removeItem(OAUTH_STATE_KEY);
          sessionStorage.removeItem(OAUTH_VERIFIER_KEY);
          sessionStorage.removeItem(OAUTH_RETURN_KEY);
        } catch {
          // Handled below
        }
        if (
          !code ||
          !returnedState ||
          !expectedState ||
          returnedState !== expectedState ||
          !verifier
        ) {
          const message =
            "Invalid or expired sign-in state. Please try signing in again.";
          setError(message);
          return { ok: false, code: "INVALID_STATE", message };
        }
        if (!config.domain || !config.clientId || !config.redirectUri) {
          const message =
            "OAuth token exchange requires Cognito domain configuration.";
          setError(message);
          return { ok: false, code: "AUTH_NOT_CONFIGURED", message };
        }
        const body = new URLSearchParams({
          grant_type: "authorization_code",
          client_id: config.clientId,
          code,
          redirect_uri: config.redirectUri,
          code_verifier: verifier,
        });
        const resp = await fetch(`https://${config.domain}/oauth2/token`, {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: body.toString(),
        });
        if (!resp.ok) {
          const message = "Could not complete Google Sign-In. Please try again.";
          setError(message);
          return { ok: false, code: "TOKEN_EXCHANGE_FAILED", message };
        }
        const data = (await resp.json()) as {
          access_token?: string;
          id_token?: string;
          refresh_token?: string;
          expires_in?: number;
        };
        if (!data.access_token) {
          const message = "No access token returned by identity provider.";
          setError(message);
          return { ok: false, code: "MISSING_TOKEN", message };
        }
        const tokens: OAuthTokens = {
          access_token: data.access_token,
          id_token: data.id_token,
          refresh_token: data.refresh_token,
          expires_at:
            Date.now() + Math.max(60, Number(data.expires_in ?? 3600)) * 1000,
        };
        oauthTokensRef.current = tokens;
        saveOAuthTokens(tokens);
        const nextUser = userFromOAuthTokens(tokens);
        if (!nextUser) {
          clearSessionState();
          return {
            ok: false,
            code: "INVALID_TOKEN",
            message: "Could not read user identity from token.",
          };
        }
        setUser(nextUser);
        setSessionExpired(false);
        return { ok: true, message: "Signed in with Google.", returnTo };
      })();

      oauthCallbackRef.current = { search, promise: work };
      return work;
    },
    [config.domain, config.clientId, config.redirectUri, clearSessionState],
  );

  const signOut = useCallback(() => {
    const wasGoogle = user?.provider === "google";
    if (cognito) {
      void cognito.signOut().catch(() => {});
    }
    clearSessionState();
    setSessionExpired(false);
    if (wasGoogle && config.domain && config.clientId && config.logoutUri) {
      const url = new URL(`https://${config.domain}/logout`);
      url.searchParams.set("client_id", config.clientId);
      url.searchParams.set("logout_uri", config.logoutUri);
      window.location.assign(url.toString());
    }
  }, [
    cognito,
    user?.provider,
    clearSessionState,
    config.domain,
    config.clientId,
    config.logoutUri,
  ]);

  return (
    <AuthContext.Provider
      value={{
        user,
        authEnabled: config.enabled,
        configured,
        authReady,
        sessionExpired,
        loading,
        error,
        pendingVerificationEmail,
        setPendingVerificationEmail,
        signIn,
        register,
        confirmEmail,
        resendVerificationCode,
        requestPasswordReset,
        confirmPasswordReset,
        changePassword,
        signInWithGoogle,
        completeOAuthCallback,
        getAccessToken,
        signOut,
        clearError,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
