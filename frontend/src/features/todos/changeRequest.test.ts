/** The keys a change request uses for lifecycle dates, and how a proposed
 *  value is compared with the card's. */
import { describe, it, expect } from "vitest";
import i18n from "@/i18n";
import { lifecycleFields, requestableValues, sameValue } from "./changeRequest";

describe("lifecycleFields", () => {
  it("offers each phase as a date field keyed as the server keys it", () => {
    const fields = lifecycleFields(i18n.t);
    expect(fields.map((f) => f.key)).toEqual([
      "lifecycle.plan",
      "lifecycle.phaseIn",
      "lifecycle.active",
      "lifecycle.phaseOut",
      "lifecycle.endOfLife",
    ]);
    expect(fields.every((f) => f.type === "date")).toBe(true);
    expect(fields[3].label).toBe("Phase Out");
  });
});

describe("requestableValues", () => {
  it("puts the lifecycle dates beside the attributes", () => {
    expect(
      requestableValues({ attributes: { notes: "x" }, lifecycle: { active: "2024-01-01" } }),
    ).toEqual({ notes: "x", "lifecycle.active": "2024-01-01" });
  });

  it("is empty for a card not loaded yet", () => {
    expect(requestableValues(undefined)).toEqual({});
  });
});

describe("sameValue", () => {
  it("treats a cleared value as an unset one", () => {
    expect(sameValue(undefined, null)).toBe(true);
    expect(sameValue("", undefined)).toBe(true);
    expect(sameValue("2024-01-01", "2024-01-01")).toBe(true);
    expect(sameValue("2024-01-01", undefined)).toBe(false);
    expect(sameValue(0, undefined)).toBe(false);
  });
});
