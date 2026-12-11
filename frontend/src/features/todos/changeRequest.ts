import type { TFunction } from "i18next";
import { PHASES } from "@/lib/lifecyclePhases";
import type { Card, FieldDef, Todo } from "@/types";

/** A change request: a todo asking for fields of its card to change. */
export function isChangeRequest(todo: Pick<Todo, "kind">): boolean {
  return todo.kind === "change_request";
}

/** Statuses a change request is still being worked in. */
export function isActiveRequest(todo: Pick<Todo, "status">): boolean {
  return todo.status === "open" || todo.status === "in_progress";
}

const LIFECYCLE_PREFIX = "lifecycle.";

/**
 * The card's lifecycle dates as date fields a request can name, keyed
 * `lifecycle.<phase>` as the server keys them and labelled as the lifecycle
 * section labels them (`common:lifecycle.<phase>`, the same key).
 */
export function lifecycleFields(t: TFunction): FieldDef[] {
  return PHASES.map((phase) => ({
    key: `${LIFECYCLE_PREFIX}${phase}`,
    label: t(`common:${LIFECYCLE_PREFIX}${phase}`),
    type: "date",
  }));
}

/** A card's current values under the keys a request uses: its attributes,
 *  plus each lifecycle date as `lifecycle.<phase>`. */
export function requestableValues(card: Pick<Card, "attributes" | "lifecycle"> | undefined) {
  const lifecycle = Object.entries(card?.lifecycle ?? {}).map(
    ([phase, value]) => [`${LIFECYCLE_PREFIX}${phase}`, value] as const,
  );
  return { ...(card?.attributes ?? {}), ...Object.fromEntries(lifecycle) } as Record<
    string,
    unknown
  >;
}

/** Whether a proposed value is what the card holds; a cleared value and an
 *  unset one are the same. */
export function sameValue(a: unknown, b: unknown): boolean {
  return (a ?? "") === (b ?? "");
}
