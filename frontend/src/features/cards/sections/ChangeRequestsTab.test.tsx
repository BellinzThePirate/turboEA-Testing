/**
 * A card's Change Requests tab: its requests without repeating the card's
 * name, an empty state, and the button that raises one on this card.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { screen } from "@testing-library/react";

vi.mock("@/api/client", () => import("@/test/apiMock").then((m) => m.apiClientModule()));
vi.mock("@/hooks/useMetamodel", () => import("@/test/hooks").then((m) => m.useMetamodelModule()));
vi.mock("@/hooks/useCurrency", () => ({
  useCurrency: () => ({ fmt: (v: number) => `$${v}`, symbol: "$" }),
}));
vi.mock("@/hooks/useDateFormat", () => ({
  useDateFormat: () => ({ formatDate: (v: string) => v }),
}));
vi.mock("@/features/change-requests/ChangeRequestDialog", () => ({
  default: ({ card }: { card: { name: string } }) => <div>dialog for {card.name}</div>,
}));

import { mockApi } from "@/test/apiMock";
import { withMetamodel } from "@/test/hooks";
import { APPLICATION_TYPE } from "@/test/fixtures/metamodel";
import { renderWithProviders } from "@/test/render";
import ChangeRequestsTab from "./ChangeRequestsTab";

beforeEach(() => {
  mockApi.reset();
  withMetamodel([APPLICATION_TYPE], []);
});

describe("ChangeRequestsTab", () => {
  it("lists the card's requests without linking the card again", async () => {
    mockApi.on("get", "/cards/c1/change-requests", [
      {
        id: "cr1",
        reason: "Docs moved",
        status: "open",
        card_id: "c1",
        card_name: "Billing",
        card_type: "Application",
        requester_name: "Rita",
        assignee_name: null,
        proposed_changes: {},
      },
    ]);
    renderWithProviders(<ChangeRequestsTab cardId="c1" cardName="Billing" cardType="Application" />);
    expect(await screen.findByText("Docs moved")).toBeInTheDocument();
    expect(screen.getByText(/Unassigned/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Billing" })).not.toBeInTheDocument();
  });

  it("says when there are none, and raises one on this card", async () => {
    mockApi.on("get", "/cards/c1/change-requests", []);
    const { user } = renderWithProviders(
      <ChangeRequestsTab cardId="c1" cardName="Billing" cardType="Application" />,
    );
    expect(await screen.findByText("No change requests here.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Request change/ }));
    expect(screen.getByText("dialog for Billing")).toBeInTheDocument();
  });
});
