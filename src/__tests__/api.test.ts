import { describe, expect, it, vi, afterEach } from "vitest";
import { ApiError, apiRequest } from "../api";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("apiRequest", () => {
  it("returns parsed JSON on HTTP 200", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ ok: true, value: 42 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    const data = await apiRequest<{ ok: boolean; value: number }>("/api/status");
    expect(data).toEqual({ ok: true, value: 42 });
  });

  it("extracts structured FastAPI detail message and code on HTTP 409", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({ detail: { code: "revision_conflict", message: "Modified elsewhere." } }),
          { status: 409, headers: { "content-type": "application/json" } },
        ),
      ),
    );
    await expect(apiRequest("/api/decisions/save", { method: "POST" })).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      code: "revision_conflict",
      message: "Modified elsewhere.",
    });
  });

  it("retries safe GET on 503 and succeeds on second attempt", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("", { status: 503, headers: { "retry-after": "0" } }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const result = await apiRequest<{ ok: boolean }>("/api/history", { maxRetries: 1 });
    expect(result.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("never auto-retries POST mutations on 503", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("", { status: 503 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(
      apiRequest("/api/chat", { method: "POST", body: JSON.stringify({ message: "hi" }) }),
    ).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("throws invalid_json when HTTP 200 returns malformed JSON", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response("{broken", { status: 200, headers: { "content-type": "application/json" } }),
      ),
    );
    await expect(apiRequest("/api/status", { maxRetries: 0 })).rejects.toMatchObject({
      code: "invalid_json",
    });
  });

  it("maps network failure to recoverable network_error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(apiRequest("/api/status", { maxRetries: 0 })).rejects.toMatchObject({
      code: "network_error",
      recoverable: true,
    });
  });

  it("respects external AbortSignal cancellation", async () => {
    const controller = new AbortController();
    controller.abort();
    vi.stubGlobal("fetch", vi.fn());
    await expect(apiRequest("/api/status", { signal: controller.signal })).rejects.toMatchObject({
      code: "aborted",
    });
  });
});
