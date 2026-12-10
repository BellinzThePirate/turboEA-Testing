import type { Todo } from "@/types";

/** A change request: a todo asking for fields of its card to change. */
export function isChangeRequest(todo: Pick<Todo, "kind">): boolean {
  return todo.kind === "change_request";
}

/** Statuses a change request is still being worked in. */
export function isActiveRequest(todo: Pick<Todo, "status">): boolean {
  return todo.status === "open" || todo.status === "in_progress";
}
