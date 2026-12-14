/**
 * Global error boundary — the "CONTROL" link (RA-8513).
 *
 * The link is a next/link, not a plain anchor (lint: no-html-link-for-pages).
 * A Link to a URL the user is already on does not clear an error boundary, so
 * the link must also call reset(); otherwise the boundary stays up and the
 * link looks dead.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import GlobalError from "@/app/error";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderBoundary() {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const reset = vi.fn();
  render(<GlobalError error={Object.assign(new Error("boom"), { digest: "d1" })} reset={reset} />);
  return reset;
}

describe("app/error.tsx control link", () => {
  it("points at /control", () => {
    renderBoundary();
    expect(screen.getByRole("link", { name: /control/i }).getAttribute("href")).toBe("/control");
  });

  it("clears the error boundary when clicked", () => {
    const reset = renderBoundary();
    fireEvent.click(screen.getByRole("link", { name: /control/i }));
    expect(reset).toHaveBeenCalledTimes(1);
  });

  it("RETRY still clears the error boundary", () => {
    const reset = renderBoundary();
    fireEvent.click(screen.getByRole("button", { name: "RETRY" }));
    expect(reset).toHaveBeenCalledTimes(1);
  });
});
