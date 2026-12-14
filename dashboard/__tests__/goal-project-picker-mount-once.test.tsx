/**
 * GoalProjectPicker loads the brief list once, on mount (RA-8513).
 *
 * The mount effect reads loadAndSelect through a ref instead of listing it as a
 * dependency. Listing it would refetch on every render, and selecting a brief
 * re-renders the picker with a new selectedId.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import GoalProjectPicker from "@/components/control/GoalProjectPicker";
import { fetchProxyJSON } from "@/lib/pi-ceo-fetch";

vi.mock("@/lib/pi-ceo-fetch", () => ({
  fetchProxyJSON: vi.fn(),
}));

const mockedProxy = vi.mocked(fetchProxyJSON);

const project = (id: string, title: string) => ({
  id,
  title,
  description: "",
  audience: "",
  problem: "",
  users: "",
  outcomes: "",
  constraints: "",
  out_of_scope: "",
});

beforeEach(() => {
  mockedProxy.mockReset();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

afterEach(cleanup);

describe("GoalProjectPicker mount load", () => {
  it("fetches once on mount and does not refetch when a project is selected", async () => {
    mockedProxy.mockResolvedValue({ projects: [project("a", "Brief A"), project("b", "Brief B")] });
    const props = { disabled: false, onSelect: vi.fn(), onClear: vi.fn() };

    const { rerender } = render(<GoalProjectPicker selectedId="" {...props} />);
    await screen.findByRole("option", { name: "Brief A" });
    expect(mockedProxy).toHaveBeenCalledTimes(1);

    // Selecting a project re-renders the picker with a new selectedId and new callbacks.
    rerender(<GoalProjectPicker selectedId="b" disabled={false} onSelect={vi.fn()} onClear={vi.fn()} />);
    rerender(<GoalProjectPicker selectedId="a" disabled={false} onSelect={vi.fn()} onClear={vi.fn()} />);
    await waitFor(() => expect(screen.getByRole("option", { name: "Brief B" })).toBeTruthy());
    expect(mockedProxy).toHaveBeenCalledTimes(1);
  });
});
