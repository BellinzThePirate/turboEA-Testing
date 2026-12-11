/**
 * The New change request dialog: fields offered are the ones a person may
 * type into (never read-only or calculated), each starts from the card's
 * current value, and the request posts the proposed values with the reason
 * as its description.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/api/client", () => import("@/test/apiMock").then((m) => m.apiClientModule()));
vi.mock("@/hooks/useMetamodel", async () => {
  const { APPLICATION_TYPE, makeField, makeSection } = await import("@/test/fixtures/metamodel");
  // A field the metamodel keeps out of change requests, as the TIME model is.
  const type = {
    ...APPLICATION_TYPE,
    fields_schema: [
      ...APPLICATION_TYPE.fields_schema,
      makeSection({
        section: "Fit",
        fields: [
          makeField({
            key: "timeModel",
            label: "TIME Model",
            type: "single_select",
            noChangeRequests: true,
          }),
        ],
      }),
    ],
  };
  return { useMetamodel: () => ({ types: [type], relationTypes: [], loading: false }) };
});
vi.mock("@/hooks/useCalculatedFields", () => ({
  useCalculatedFields: () => ({
    isCalculated: (type: string, key: string) => type === "Application" && key === "coverage",
  }),
}));
vi.mock("@/hooks/useCurrency", () => ({
  useCurrency: () => ({ fmt: (v: number) => `$${v}`, symbol: "$" }),
}));

import { mockApi } from "@/test/apiMock";
import ChangeRequestDialog from "./ChangeRequestDialog";

const CARD = { id: "c1", name: "Billing", type: "Application" };

beforeEach(() => {
  mockApi.reset();
  // Only the admins, as the server lists them.
  mockApi.on("get", "/cards/c1/change-request-handlers", [
    { id: "u-editor", display_name: "Erin Editor" },
  ]);
  mockApi.on("get", "/cards/c1", {
    id: "c1",
    name: "Billing",
    type: "Application",
    attributes: { notes: "Old note" },
    lifecycle: { active: "2024-01-01" },
  });
  mockApi.on("post", "/cards/c1/todos", { id: "new" });
});

function renderDialog() {
  const onCreated = vi.fn();
  const onClose = vi.fn();
  render(<ChangeRequestDialog open card={CARD} onCreated={onCreated} onClose={onClose} />);
  return { onCreated, onClose };
}

async function openFieldList() {
  const input = screen.getByRole("combobox", { name: "Fields to change" });
  // The list opens once the card's current values have loaded.
  await waitFor(() => expect(input).toBeEnabled());
  await userEvent.click(input);
  return screen.findByRole("listbox");
}

describe("ChangeRequestDialog", () => {
  it("offers only fields a person may edit", async () => {
    renderDialog();
    const list = await openFieldList();
    expect(within(list).getByText("Notes")).toBeInTheDocument();
    // vendorScore is read-only, coverage is a calculation's target.
    expect(within(list).queryByText("Vendor Score")).not.toBeInTheDocument();
    expect(within(list).queryByText("Test Coverage")).not.toBeInTheDocument();
    // The metamodel keeps the TIME model out of change requests.
    expect(within(list).queryByText("TIME Model")).not.toBeInTheDocument();
  });

  it("offers the lifecycle dates, each starting from the card's date", async () => {
    renderDialog();
    const list = await openFieldList();
    for (const phase of ["Plan", "Phase In", "Phase Out", "End of Life"]) {
      expect(within(list).getByText(phase)).toBeInTheDocument();
    }
    await userEvent.click(within(list).getByText("Active"));
    expect(await screen.findByText("Active now")).toBeInTheDocument();
    expect(screen.getAllByText("2024-01-01").length).toBeGreaterThan(0);
  });

  it("cannot be sent without a field, a change and a reason", async () => {
    renderDialog();
    const send = screen.getByRole("button", { name: "Send request" });
    expect(send).toBeDisabled();
    await userEvent.click(within(await openFieldList()).getByText("Notes"));
    await userEvent.type(screen.getByRole("textbox", { name: "Reason" }), "Out of date");
    // The field still holds the card's value: nothing to change yet.
    expect(await screen.findByText(/what the card already holds/)).toBeInTheDocument();
    expect(send).toBeDisabled();
  });

  it("sends the proposed value with the reason as description", async () => {
    const { onCreated, onClose } = renderDialog();
    await userEvent.click(within(await openFieldList()).getByText("Notes"));
    const editor = await screen.findByRole("textbox", { name: "Notes" });
    await waitFor(() => expect(editor).toHaveValue("Old note"));
    await userEvent.clear(editor);
    await userEvent.type(editor, "New note");
    await userEvent.type(screen.getByRole("textbox", { name: "Reason" }), "  Out of date ");
    await userEvent.click(screen.getByRole("button", { name: "Send request" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: "new" }));
    expect(onClose).toHaveBeenCalled();
    expect(mockApi.callsOf("post", "/cards/c1/todos")[0].body).toEqual({
      kind: "change_request",
      description: "Out of date",
      proposed_changes: { notes: "New note" },
    });
  });

  it("offers as assignees only the people who can edit the card, and sends the pick", async () => {
    const { onCreated } = renderDialog();
    const assignee = screen.getByRole("combobox", { name: "Assign to" });
    await userEvent.click(assignee);
    const options = await screen.findAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["Erin Editor"]);
    await userEvent.click(options[0]);

    await userEvent.click(within(await openFieldList()).getByText("Notes"));
    const editor = await screen.findByRole("textbox", { name: "Notes" });
    await waitFor(() => expect(editor).toHaveValue("Old note"));
    await userEvent.type(editor, "!");
    await userEvent.type(screen.getByRole("textbox", { name: "Reason" }), "Why");
    await userEvent.click(screen.getByRole("button", { name: "Send request" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(mockApi.callsOf("post", "/cards/c1/todos")[0].body).toMatchObject({
      assigned_to: "u-editor",
    });
    expect(mockApi.callsOf("get", "/users")).toHaveLength(0);
  });

  it("shows the server's refusal and stays open", async () => {
    mockApi.fail("post", "/cards/c1/todos", 400, "Unknown field");
    const { onCreated, onClose } = renderDialog();
    await userEvent.click(within(await openFieldList()).getByText("Notes"));
    const editor = await screen.findByRole("textbox", { name: "Notes" });
    await waitFor(() => expect(editor).toHaveValue("Old note"));
    await userEvent.type(editor, "!");
    await userEvent.type(screen.getByRole("textbox", { name: "Reason" }), "Why");
    await userEvent.click(screen.getByRole("button", { name: "Send request" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("fixes the type and card when opened from a card", () => {
    renderDialog();
    expect(screen.getByRole("combobox", { name: "Card type" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });
});
