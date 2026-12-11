/**
 * The Change Requests page: the Assigned / Requested / All lists (All only for
 * a `change_requests.manage` holder), the Active / Closed filter, the search
 * box over the loaded rows, and `?id=` pinning one request above the list.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";

vi.mock("@/api/client", () => import("@/test/apiMock").then((m) => m.apiClientModule()));
vi.mock("@/hooks/useMetamodel", () => import("@/test/hooks").then((m) => m.useMetamodelModule()));
vi.mock("@/hooks/useCurrency", () => ({
  useCurrency: () => ({ fmt: (v: number) => `$${v}`, symbol: "$" }),
}));
vi.mock("@/hooks/useDateFormat", () => ({
  useDateFormat: () => ({ formatDate: (v: string) => `D:${v}` }),
}));

import { mockApi } from "@/test/apiMock";
import { withMetamodel } from "@/test/hooks";
import { APPLICATION_TYPE } from "@/test/fixtures/metamodel";
import { makeUser, renderWithProviders, userWith } from "@/test/render";
import type { ChangeRequest } from "@/types";
import ChangeRequestsPage from "./ChangeRequestsPage";

function request(overrides: Partial<ChangeRequest> = {}): ChangeRequest {
  return {
    id: "cr1",
    reason: "Docs moved",
    status: "open",
    card_id: "c1",
    card_name: "Billing",
    card_type: "Application",
    requested_by: "u-req",
    requester_name: "Rita Requester",
    assigned_to: "u-me",
    assignee_name: "Erin Editor",
    due_date: null,
    resolution_note: null,
    resolved_by: null,
    resolver_name: null,
    resolved_at: null,
    created_at: null,
    updated_at: null,
    proposed_changes: { notes: { old: "Old note", new: "New note" } },
    ...overrides,
  };
}

const ME = makeUser({ id: "u-me", permissions: {} });

beforeEach(() => {
  mockApi.reset();
  withMetamodel([APPLICATION_TYPE], []);
  mockApi.on("get", "/change-requests?scope=assigned&status=active", [
    request(),
    request({ id: "cr2", reason: "Owner changed", card_name: "Payroll" }),
  ]);
  mockApi.on("get", "/change-requests?scope=assigned&status=closed", [
    request({ id: "cr3", reason: "Was wrong", status: "rejected" }),
  ]);
  mockApi.on("get", "/change-requests?scope=requested&status=active", []);
});

describe("ChangeRequestsPage", () => {
  it("lists the active requests assigned to me, with who asked and the values", async () => {
    renderWithProviders(<ChangeRequestsPage />, { user: ME });
    expect(await screen.findByText("Docs moved")).toBeInTheDocument();
    expect(screen.getByText("Owner changed")).toBeInTheDocument();
    expect(screen.getAllByText(/Requested by Rita Requester/)).toHaveLength(2);
    expect(screen.getAllByRole("table", { name: "Fields to change" })[0]).toHaveTextContent(
      "New note",
    );
  });

  it("offers All only to someone who manages change requests", async () => {
    const { unmount } = renderWithProviders(<ChangeRequestsPage />, { user: ME });
    await screen.findByText("Docs moved");
    expect(screen.queryByRole("tab", { name: "All" })).not.toBeInTheDocument();
    unmount();

    mockApi.on("get", "/change-requests?scope=all&status=active", [
      request({ id: "cr9", reason: "Someone else's" }),
    ]);
    const { user } = renderWithProviders(<ChangeRequestsPage />, {
      user: userWith("change_requests.manage"),
    });
    await user.click(await screen.findByRole("tab", { name: "All" }));
    expect(await screen.findByText("Someone else's")).toBeInTheDocument();
  });

  it("switches to the requests I raised", async () => {
    const { user } = renderWithProviders(<ChangeRequestsPage />, { user: ME });
    await screen.findByText("Docs moved");
    await user.click(screen.getByRole("tab", { name: "Requested by me" }));
    expect(await screen.findByText("No change requests here.")).toBeInTheDocument();
  });

  it("shows closed requests on Closed", async () => {
    const { user } = renderWithProviders(<ChangeRequestsPage />, { user: ME });
    await screen.findByText("Docs moved");
    await user.click(screen.getByRole("button", { name: "Closed" }));
    expect(await screen.findByText("Was wrong")).toBeInTheDocument();
    expect(screen.queryByText("Docs moved")).not.toBeInTheDocument();
  });

  it("narrows the list by the search box on the first keystrokes", async () => {
    const { user } = renderWithProviders(<ChangeRequestsPage />, { user: ME });
    await screen.findByText("Docs moved");
    await user.type(screen.getByRole("textbox", { name: "Search change requests" }), "payr");
    expect(screen.queryByText("Docs moved")).not.toBeInTheDocument();
    expect(screen.getByText("Owner changed")).toBeInTheDocument();
  });

  it("pins the linked request above the list", async () => {
    mockApi.on("get", "/change-requests/cr7", request({ id: "cr7", reason: "Linked one" }));
    renderWithProviders(<ChangeRequestsPage />, { user: ME, route: "/?id=cr7" });
    expect(await screen.findByText("Linked one")).toBeInTheDocument();
    expect(screen.getByText("Linked change request")).toBeInTheDocument();
  });

  it("says so when the linked request is gone", async () => {
    mockApi.fail("get", "/change-requests/gone", 404, "Change request not found");
    renderWithProviders(<ChangeRequestsPage />, { user: ME, route: "/?id=gone" });
    expect(await screen.findByText(/no longer exists/)).toBeInTheDocument();
  });

  it("marks an overdue active request", async () => {
    mockApi.on("get", "/change-requests?scope=assigned&status=active", [
      request({ due_date: "2000-01-01" }),
    ]);
    renderWithProviders(<ChangeRequestsPage />, { user: ME });
    const due = await screen.findByText("Due D:2000-01-01");
    expect(due).toHaveStyle({ fontWeight: "600" });
  });

  it("reloads the list after the assignee starts work", async () => {
    mockApi.on("patch", "/change-requests/cr1", request({ status: "in_progress" }));
    const { user } = renderWithProviders(<ChangeRequestsPage />, { user: ME });
    const row = (await screen.findByText("Docs moved")).closest(".MuiCard-root") as HTMLElement;
    const before = mockApi.callsOf("get", "/change-requests?scope=assigned&status=active").length;
    await user.click(within(row).getByRole("button", { name: /Start$/ }));
    await waitFor(() =>
      expect(
        mockApi.callsOf("get", "/change-requests?scope=assigned&status=active").length,
      ).toBeGreaterThan(before),
    );
  });
});
