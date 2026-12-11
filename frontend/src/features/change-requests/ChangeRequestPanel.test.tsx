/**
 * A change request's row parts: the status chip, the field table (current →
 * proposed, values hidden when redacted) and the handler's actions — Start,
 * Resolve (applies, optional note) and Reject (reason required) — offered to
 * the assignee or a `change_requests.manage` holder only, and only while open —
 * and Withdraw for the requester while it is active (Delete for a manager).
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/api/client", () => import("@/test/apiMock").then((m) => m.apiClientModule()));

const authRef = vi.hoisted(() => ({
  user: null as null | { id: string; permissions: Record<string, boolean> },
}));
vi.mock("@/hooks/AuthContext", () => ({
  useOptionalAuthUser: () => authRef.user,
  useAuthContext: () => ({ user: authRef.user, refreshUser: vi.fn() }),
}));
vi.mock("@/hooks/useMetamodel", async () => {
  const { APPLICATION_TYPE } = await import("@/test/fixtures/metamodel");
  return { useMetamodel: () => ({ types: [APPLICATION_TYPE], relationTypes: [], loading: false }) };
});
vi.mock("@/hooks/useCurrency", () => ({
  useCurrency: () => ({ fmt: (v: number) => `$${v}`, symbol: "$" }),
}));

import { mockApi } from "@/test/apiMock";
import type { ChangeRequest } from "@/types";
import {
  ChangeRequestActions,
  ChangeRequestDetails,
  ChangeRequestStatusChip,
} from "./ChangeRequestPanel";
import { isActiveRequest } from "./changeRequest";

const ASSIGNEE = "u-assignee";
const REQUESTER = "u-requester";

function request(overrides: Partial<ChangeRequest> = {}): ChangeRequest {
  return {
    id: "cr1",
    reason: "Docs moved",
    status: "open",
    card_id: "c1",
    card_name: "Billing",
    card_type: "Application",
    requested_by: REQUESTER,
    requester_name: "Rita Requester",
    assigned_to: ASSIGNEE,
    assignee_name: "Erin Editor",
    due_date: null,
    resolution_note: null,
    resolved_by: null,
    resolver_name: null,
    resolved_at: null,
    created_at: null,
    updated_at: null,
    proposed_changes: {
      notes: { old: "Old note", new: "New note" },
    },
    ...overrides,
  };
}

beforeEach(() => {
  mockApi.reset();
  authRef.user = { id: ASSIGNEE, permissions: {} };
});

describe("helpers", () => {
  it("counts open and in progress as active", () => {
    expect(isActiveRequest({ status: "open" })).toBe(true);
    expect(isActiveRequest({ status: "in_progress" })).toBe(true);
    expect(isActiveRequest({ status: "resolved" })).toBe(false);
    expect(isActiveRequest({ status: "rejected" })).toBe(false);
  });
});

describe("ChangeRequestStatusChip", () => {
  it("labels each status", () => {
    const { rerender } = render(<ChangeRequestStatusChip status="in_progress" />);
    expect(screen.getByText("In progress")).toBeInTheDocument();
    rerender(<ChangeRequestStatusChip status="rejected" />);
    expect(screen.getByText("Rejected")).toBeInTheDocument();
  });
});

describe("ChangeRequestDetails", () => {
  it("lists each field with its current and proposed value", () => {
    render(<ChangeRequestDetails request={request()} />);
    const table = screen.getByRole("table", { name: "Fields to change" });
    expect(table).toHaveTextContent("Notes");
    expect(table).toHaveTextContent("Old note");
    expect(table).toHaveTextContent("New note");
  });

  it("shows a field the type no longer has by its key and raw value", () => {
    render(
      <ChangeRequestDetails
        request={request({ proposed_changes: { gone: { old: "a", new: "b" } } })}
      />,
    );
    const table = screen.getByRole("table");
    expect(table).toHaveTextContent("gone");
    expect(table).toHaveTextContent("b");
  });

  it("names a lifecycle date by its phase", () => {
    render(
      <ChangeRequestDetails
        request={request({
          proposed_changes: { "lifecycle.phaseOut": { old: null, new: "2027-06-30" } },
        })}
      />,
    );
    const row = screen.getByRole("row", { name: /Phase Out/ });
    expect(row).toHaveTextContent("2027-06-30");
  });

  it("never shows a redacted cost value", () => {
    render(
      <ChangeRequestDetails
        request={request({
          proposed_changes: { costTotalAnnual: { old: null, new: null, redacted: true } },
        })}
      />,
    );
    expect(screen.getByRole("table")).toHaveTextContent("Total Annual Cost");
    expect(screen.queryByText(/\$/)).not.toBeInTheDocument();
  });

  it("shows the handler's note once closed", () => {
    render(
      <ChangeRequestDetails
        request={request({
          status: "rejected",
          resolution_note: "Still valid",
          resolver_name: "Test Admin",
        })}
      />,
    );
    expect(screen.getByText(/Note from Test Admin/)).toBeInTheDocument();
    expect(screen.getByText(/Still valid/)).toBeInTheDocument();
  });
});

describe("ChangeRequestActions", () => {
  it("offers nothing to someone who does not handle the request", () => {
    authRef.user = { id: "someone-else", permissions: {} };
    const { container } = render(<ChangeRequestActions request={request()} onChanged={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("offers the actions to a change_requests.manage holder", () => {
    authRef.user = { id: "someone-else", permissions: { "change_requests.manage": true } };
    render(<ChangeRequestActions request={request()} onChanged={vi.fn()} />);
    expect(screen.getByRole("button", { name: /Resolve$/ })).toBeInTheDocument();
  });

  it("offers nothing once the request is closed", () => {
    const { container } = render(
      <ChangeRequestActions request={request({ status: "resolved" })} onChanged={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("starts work on an open request", async () => {
    const started = request({ status: "in_progress" });
    mockApi.on("patch", "/change-requests/cr1", started);
    const onChanged = vi.fn();
    render(<ChangeRequestActions request={request()} onChanged={onChanged} />);
    await userEvent.click(screen.getByRole("button", { name: /Start$/ }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(started));
    expect(mockApi.callsOf("patch", "/change-requests/cr1")[0].body).toEqual({ status: "in_progress" });
  });

  it("does not offer Start once the request is in progress", () => {
    render(<ChangeRequestActions request={request({ status: "in_progress" })} onChanged={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /Start$/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Reject$/ })).toBeInTheDocument();
  });

  it("resolves with an optional note", async () => {
    const resolved = request({ status: "resolved" });
    mockApi.on("post", "/change-requests/cr1/resolve", resolved);
    const onChanged = vi.fn();
    render(<ChangeRequestActions request={request()} onChanged={onChanged} />);
    await userEvent.click(screen.getByRole("button", { name: /Resolve$/ }));
    expect(await screen.findByText(/writes the proposed values to Billing/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Apply and resolve" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(resolved));
    expect(mockApi.callsOf("post", "/change-requests/cr1/resolve")[0].body).toEqual({ note: null });
  });

  it("needs a reason to reject, and sends it", async () => {
    mockApi.on("post", "/change-requests/cr1/reject", request({ status: "rejected" }));
    const onChanged = vi.fn();
    render(<ChangeRequestActions request={request()} onChanged={onChanged} />);
    await userEvent.click(screen.getByRole("button", { name: /Reject$/ }));
    const dialog = await screen.findByRole("dialog");
    const confirm = Array.from(dialog.querySelectorAll("button")).find(
      (b) => b.textContent === "Reject",
    ) as HTMLButtonElement;
    expect(confirm).toBeDisabled();
    await userEvent.type(
      screen.getByRole("textbox", { name: "Why is this request rejected?" }),
      "  Not needed ",
    );
    expect(confirm).toBeEnabled();
    await userEvent.click(confirm);
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(mockApi.callsOf("post", "/change-requests/cr1/reject")[0].body).toEqual({ note: "Not needed" });
  });

  it("keeps the dialog open with the server's refusal", async () => {
    mockApi.fail("post", "/change-requests/cr1/resolve", 403, "You need edit rights on the card");
    const onChanged = vi.fn();
    render(<ChangeRequestActions request={request()} onChanged={onChanged} />);
    await userEvent.click(screen.getByRole("button", { name: /Resolve$/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Apply and resolve" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("lets the requester withdraw an active request", async () => {
    authRef.user = { id: REQUESTER, permissions: {} };
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mockApi.on("delete", "/change-requests/cr1", null);
    const onDeleted = vi.fn();
    render(
      <ChangeRequestActions request={request()} onChanged={vi.fn()} onDeleted={onDeleted} />,
    );
    expect(screen.queryByRole("button", { name: /Resolve$/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Withdraw$/ }));
    await waitFor(() => expect(onDeleted).toHaveBeenCalled());
    expect(mockApi.callsOf("delete", "/change-requests/cr1")).toHaveLength(1);
  });

  it("does not withdraw when the requester cancels", async () => {
    authRef.user = { id: REQUESTER, permissions: {} };
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const onDeleted = vi.fn();
    render(
      <ChangeRequestActions request={request()} onChanged={vi.fn()} onDeleted={onDeleted} />,
    );
    await userEvent.click(screen.getByRole("button", { name: /Withdraw$/ }));
    expect(mockApi.callsOf("delete", "/change-requests/cr1")).toHaveLength(0);
    expect(onDeleted).not.toHaveBeenCalled();
  });

  it("offers the requester nothing once the request is closed", () => {
    authRef.user = { id: REQUESTER, permissions: {} };
    const { container } = render(
      <ChangeRequestActions
        request={request({ status: "rejected" })}
        onChanged={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("lets a manager delete a closed request", () => {
    authRef.user = { id: "someone-else", permissions: { "change_requests.manage": true } };
    render(
      <ChangeRequestActions
        request={request({ status: "resolved" })}
        onChanged={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: /Delete$/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Resolve$/ })).not.toBeInTheDocument();
  });
});
