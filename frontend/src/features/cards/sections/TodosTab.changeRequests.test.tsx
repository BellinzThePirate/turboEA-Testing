/**
 * Card Detail → Todos tab with change requests: the Request change button
 * opens the dialog fixed on this card, and a request row shows its status
 * and field table with no completion toggle.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/api/client", () => import("@/test/apiMock").then((m) => m.apiClientModule()));
vi.mock("@/hooks/AuthContext", () => ({
  useOptionalAuthUser: () => ({ id: "someone", permissions: {} }),
  useAuthContext: () => ({ user: { id: "someone", permissions: {} }, refreshUser: vi.fn() }),
}));
vi.mock("@/hooks/useMetamodel", async () => {
  const { APPLICATION_TYPE } = await import("@/test/fixtures/metamodel");
  return { useMetamodel: () => ({ types: [APPLICATION_TYPE], relationTypes: [], loading: false }) };
});
vi.mock("@/hooks/useCurrency", () => ({
  useCurrency: () => ({ fmt: (v: number) => `$${v}`, symbol: "$" }),
}));
const dialogProps = vi.hoisted(() => ({ card: null as unknown }));
vi.mock("@/features/todos/ChangeRequestDialog", () => ({
  default: (props: { card: unknown }) => {
    dialogProps.card = props.card;
    return <div role="dialog">change request dialog</div>;
  },
}));

import { mockApi } from "@/test/apiMock";
import { USERS } from "@/test/fixtures/metamodel";
import type { Todo } from "@/types";
import TodosTab from "./TodosTab";

const FS_ID = "ca4d0000-0000-4000-8000-000000000011";
const REQUEST: Todo = {
  id: "cr1",
  description: "Notes are out of date",
  status: "in_progress",
  kind: "change_request",
  card_id: FS_ID,
  card_type: "Application",
  proposed_changes: { notes: { old: "Old", new: "New" } },
};

beforeEach(() => {
  mockApi.reset();
  mockApi.on("get", `/cards/${FS_ID}/todos`, [REQUEST]);
  mockApi.on("get", "/users", USERS);
});

describe("TodosTab change requests", () => {
  it("opens the request dialog fixed on this card", async () => {
    render(<TodosTab fsId={FS_ID} cardName="Billing" cardType="Application" />);
    await userEvent.click(screen.getByRole("button", { name: /Request change$/ }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(dialogProps.card).toEqual({ id: FS_ID, name: "Billing", type: "Application" });
  });

  it("has no Request change button without the card's type", () => {
    render(<TodosTab fsId={FS_ID} />);
    expect(screen.queryByRole("button", { name: /Request change$/ })).not.toBeInTheDocument();
  });

  it("shows a request with its status and fields and no completion toggle", async () => {
    render(<TodosTab fsId={FS_ID} cardName="Billing" cardType="Application" />);
    const row = (await screen.findByText("Notes are out of date")).closest("li") as HTMLElement;
    expect(within(row).getByText("In progress")).toBeInTheDocument();
    expect(within(row).getByRole("table")).toHaveTextContent("New");
    // Only the delete button: no toggle to tick a request done.
    expect(within(row).getAllByRole("button")).toHaveLength(1);
  });
});
