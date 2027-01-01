import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { ErrorBoundary } from "../components/ErrorBoundary";

function Boom(): React.ReactElement {
  throw new Error("Simulated chart crash");
}

describe("ErrorBoundary", () => {
  it("renders fallback recovery UI when a child throws", () => {
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <ErrorBoundary fallbackTitle="Chart unavailable" fallbackMessage="Table is still valid.">
        <Boom />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText("Chart unavailable")).toBeInTheDocument();
    expect(screen.getByText("Table is still valid.")).toBeInTheDocument();
    expect(screen.getByText("Simulated chart crash")).toBeInTheDocument();
    errSpy.mockRestore();
  });
});
