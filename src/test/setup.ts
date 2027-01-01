import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";

// Keep frontend unit tests hermetic even when a developer has live Cognito values in .env.
vi.stubEnv("VITE_AUTH_ENABLED", "false");
vi.stubEnv("VITE_COGNITO_USER_POOL_ID", "");
vi.stubEnv("VITE_COGNITO_CLIENT_ID", "");
vi.stubEnv("VITE_COGNITO_DOMAIN", "");

afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
});
