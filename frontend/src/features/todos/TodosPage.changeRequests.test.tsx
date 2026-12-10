/**
 * My Tasks with change requests: a request row shows its status, the field
 * table and the handler's actions instead of a completion toggle; resolving
 * replaces the row in place; raising a new request reloads the list.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

vi.mock("@/api/client", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  isAbortError: () => false,
}));
vi.mock("@/hooks/AuthContext", () => ({
  useOptionalAuthUser: () => ({ id: "me", permissions: {} }),
  useAuthContext: () => ({ user: { id: "me", permissions: {} }, refreshUser: vi.fn() }),
}));
vi.mock("@/hooks/useMetamodel", async () => {
  const { APPLICATION_TYPE } = await import("@/test/fixtures/metamodel");
  return { useMetamodel: () => ({ types: [APPLICATION_TYPE], relationTypes: [], loading: false }) };
});
vi.mock("@/hooks/useCurrency", () => ({
  useCurrency: () => ({ fmt: (v: number) => `$${v}`, symbol: "$" }),
}));
vi.mock("./ChangeRequestDialog", () => ({
  default: ({ onCreated, onClose }: { onCreated: (t: unknown) => void; onClose: () => void }) => (
    <button
      onClick={() => {
        onCreated({ id: "new" });
        onClose();
      }}
    >
      stub-create
    </button>
  ),
}));

import { api } from "@/api/client";
import type { Todo } from "@/types";
import TodosPage from "./TodosPage";

const REQUEST: Todo = {
  id: "cr1",
  description: "Notes are out of date",
  status: "open",
  kind: "change_request",
  origin: "manual",
  card_id: "c1",
  card_name: "Billing",
  card_type: "Application",
  assigned_to: "me",
  creator_name: "Dana Lee",
  proposed_changes: { notes: { old: "Old note", new: "New note" } },
};

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(api.get).mockImplementation((path: string) =>
    Promise.resolve(path.startsWith("/todos") ? [REQUEST] : {}),
  );
});

function renderPage() {
  return render(
    <MemoryRouter>
      <TodosPage />
    </MemoryRouter>,
  );
}

async function requestRow(): Promise<HTMLElement> {
  return (await screen.findByText("Notes are out of date")).closest("li") as HTMLElement;
}

describe("TodosPage change requests", () => {
  it("shows the status, the field table and the actions — not a completion toggle", async () => {
    renderPage();
    const row = await requestRow();
    expect(within(row).getByText("Open")).toBeInTheDocument();
    const table = within(row).getByRole("table", { name: "Fields to change" });
    expect(table).toHaveTextContent("Old note");
    expect(table).toHaveTextContent("New note");
    expect(within(row).getByRole("button", { name: /Resolve$/ })).toBeInTheDocument();
    expect(within(row).queryByTitle("Activate now")).not.toBeInTheDocument();
  });

  it("replaces the row with the server's answer after resolving", async () => {
    vi.mocked(api.post).mockResolvedValue({
      ...REQUEST,
      status: "resolved",
      resolution_note: "Done",
      resolver_name: "Me",
    });
    renderPage();
    const row = await requestRow();
    await userEvent.click(within(row).getByRole("button", { name: /Resolve$/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Apply and resolve" }));
    expect(api.post).toHaveBeenCalledWith("/todos/cr1/resolve", { note: null });
    const after = await requestRow();
    await waitFor(() => expect(within(after).getByText("Resolved")).toBeInTheDocument());
    expect(within(after).queryByRole("button", { name: /Resolve$/ })).not.toBeInTheDocument();
    expect(within(after).getByText(/Note from Me/)).toBeInTheDocument();
  });

  it("reloads the list after a new request is raised", async () => {
    renderPage();
    await requestRow();
    const before = vi.mocked(api.get).mock.calls.filter(([p]) => p.startsWith("/todos")).length;
    await userEvent.click(screen.getByRole("button", { name: /New change request$/ }));
    await userEvent.click(await screen.findByRole("button", { name: "stub-create" }));
    await waitFor(() =>
      expect(
        vi.mocked(api.get).mock.calls.filter(([p]) => p.startsWith("/todos")).length,
      ).toBe(before + 1),
    );
    expect(screen.queryByRole("button", { name: "stub-create" })).not.toBeInTheDocument();
  });
});
