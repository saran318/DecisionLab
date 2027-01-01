export class ApiError extends Error {
  status: number | null;
  code: string;
  retryAfterSeconds: number | null;
  recoverable: boolean;

  constructor(
    message: string,
    opts: {
      status?: number | null;
      code?: string;
      retryAfterSeconds?: number | null;
      recoverable?: boolean;
    } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = opts.status ?? null;
    this.code = opts.code ?? "request_failed";
    this.retryAfterSeconds = opts.retryAfterSeconds ?? null;
    this.recoverable = opts.recoverable ?? true;
  }
}

export type ApiRequestOptions = RequestInit & {
  timeoutMs?: number;
  maxRetries?: number;
  skipAuth?: boolean;
};

const DEFAULT_TIMEOUT_MS = 30_000;

type TokenProvider = (forceRefresh?: boolean) => Promise<string | null>;
type SessionExpiredHandler = () => void;

let tokenProvider: TokenProvider | null = null;
let sessionExpiredHandler: SessionExpiredHandler | null = null;

export function configureApiAuth(opts: {
  getAccessToken: TokenProvider | null;
  onSessionExpired?: SessionExpiredHandler | null;
}): void {
  tokenProvider = opts.getAccessToken;
  sessionExpiredHandler = opts.onSessionExpired ?? null;
}

function resolveUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const env = (import.meta as unknown as { env?: Record<string, string | undefined> }).env ?? {};
  const base = (env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");
  if (!base) return path;
  return `${base}${path.startsWith("/") ? path : `/${path}`}`;
}

function parseRetryAfter(headerValue: string | null): number | null {
  if (!headerValue) return null;
  const numeric = Number(headerValue.trim());
  if (Number.isFinite(numeric) && numeric >= 0) {
    return numeric;
  }
  const dateMs = Date.parse(headerValue);
  if (Number.isFinite(dateMs)) {
    return Math.max(0, Math.ceil((dateMs - Date.now()) / 1000));
  }
  return null;
}

function defaultMessageForStatus(status: number): string {
  switch (status) {
    case 400:
      return "The request was invalid. Check your inputs and try again.";
    case 401:
      return "Authentication is required to complete this request.";
    case 403:
      return "You do not have permission to perform this action.";
    case 404:
      return "The requested record or session could not be found.";
    case 409:
      return "This decision conflicts with a newer state or still needs approval.";
    case 413:
      return "The request payload is too large.";
    case 422:
      return "Some decision inputs are invalid or incomplete.";
    case 429:
      return "Too many requests right now. Wait a moment and try again.";
    case 500:
      return "The backend encountered an unexpected error.";
    case 502:
    case 503:
      return "The backend service is temporarily unavailable.";
    case 504:
      return "The backend took too long to respond.";
    default:
      return "The request could not be completed.";
  }
}

function extractDetail(body: unknown, status: number): { message: string; code: string } {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return { message: detail, code: `http_${status}` };
    }
    if (detail && typeof detail === "object") {
      const msg = (detail as { message?: unknown }).message;
      const code = (detail as { code?: unknown }).code;
      return {
        message: typeof msg === "string" && msg.trim() ? msg : defaultMessageForStatus(status),
        code: typeof code === "string" && code.trim() ? code : `http_${status}`,
      };
    }
  }
  return { message: defaultMessageForStatus(status), code: `http_${status}` };
}

function wait(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      cleanup();
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      cleanup();
      reject(new ApiError("Request cancelled.", { code: "aborted", recoverable: true }));
    };
    const cleanup = () => signal?.removeEventListener("abort", onAbort);
    if (signal?.aborted) {
      onAbort();
    } else {
      signal?.addEventListener("abort", onAbort, { once: true });
    }
  });
}

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const url = resolveUrl(path);
  const method = (options.method || "GET").toUpperCase();
  const isSafeGet = method === "GET" || method === "HEAD";
  const maxRetries = isSafeGet ? (options.maxRetries ?? 1) : 0;
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  let refreshedOn401 = false;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const controller = new AbortController();
    let timedOut = false;

    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);

    const onExternalAbort = () => controller.abort();
    if (options.signal) {
      if (options.signal.aborted) {
        clearTimeout(timer);
        throw new ApiError("Request cancelled.", { code: "aborted", recoverable: true });
      }
      options.signal.addEventListener("abort", onExternalAbort, { once: true });
    }

    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...(options.headers as Record<string, string> | undefined),
      };
      if (!options.skipAuth && tokenProvider && !headers.Authorization) {
        const token = await tokenProvider(false);
        if (token) {
          headers.Authorization = `Bearer ${token}`;
        }
      }

      const response = await fetch(url, {
        ...options,
        method,
        signal: controller.signal,
        headers,
      });

      const contentType = response.headers.get("content-type") || "";
      let body: unknown = {};
      if (response.status !== 204) {
        if (contentType.includes("application/json")) {
          try {
            body = await response.json();
          } catch {
            if (response.ok) {
              throw new ApiError("The server returned invalid JSON.", {
                status: response.status,
                code: "invalid_json",
                recoverable: true,
              });
            }
          }
        } else {
          const text = await response.text().catch(() => "");
          if (text) {
            try {
              body = JSON.parse(text);
            } catch {
              body = {};
            }
          }
        }
      }

      if (!response.ok) {
        // Attempt a single-flight refresh only once for idempotent GET/HEAD 401 responses.
        if (response.status === 401 && !options.skipAuth && tokenProvider && !refreshedOn401) {
          refreshedOn401 = true;
          const renewed = await tokenProvider(true);
          if (renewed && isSafeGet) {
            attempt = Math.max(-1, attempt - 1);
            continue;
          }
          if (!renewed) {
            sessionExpiredHandler?.();
          }
        }

        const retryAfterSeconds = parseRetryAfter(response.headers.get("retry-after"));
        const { message, code } = extractDetail(body, response.status);
        const shouldRetry = isSafeGet && attempt < maxRetries && [429, 502, 503, 504].includes(response.status);
        if (shouldRetry) {
          const delayMs = retryAfterSeconds !== null ? Math.min(retryAfterSeconds * 1000, 2000) : 250 * (attempt + 1);
          await wait(delayMs, options.signal);
          continue;
        }
        throw new ApiError(message, {
          status: response.status,
          code,
          retryAfterSeconds,
          recoverable: response.status >= 500 || response.status === 429 || response.status === 409,
        });
      }

      return body as T;
    } catch (err) {
      if (err instanceof ApiError) {
        throw err;
      }
      if (timedOut) {
        if (isSafeGet && attempt < maxRetries) {
          await wait(250 * (attempt + 1), options.signal);
          continue;
        }
        throw new ApiError("The request timed out. Check if the backend is running.", {
          code: "timeout",
          recoverable: true,
        });
      }
      if (options.signal?.aborted) {
        throw new ApiError("Request cancelled.", { code: "aborted", recoverable: true });
      }
      if (isSafeGet && attempt < maxRetries) {
        await wait(250 * (attempt + 1), options.signal);
        continue;
      }
      throw new ApiError("Could not reach the DecisionLab backend. Your draft is preserved locally.", {
        code: "network_error",
        recoverable: true,
      });
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", onExternalAbort);
    }
  }

  throw new ApiError("The request could not be completed.", { code: "request_failed", recoverable: true });
}
