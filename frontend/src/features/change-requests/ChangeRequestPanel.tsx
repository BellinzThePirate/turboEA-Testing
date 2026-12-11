import { useState } from "react";
import { useTranslation } from "react-i18next";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { api } from "@/api/client";
import LinkifiedText from "@/components/LinkifiedText";
import MaterialSymbol from "@/components/MaterialSymbol";
import { useOptionalAuthUser } from "@/hooks/AuthContext";
import { useCurrency } from "@/hooks/useCurrency";
import { useMetamodel } from "@/hooks/useMetamodel";
import { usePermissions } from "@/hooks/usePermissions";
import { useFieldLabel } from "@/hooks/useResolveLabel";
import { FieldValue, safeString } from "@/features/cards/sections/cardDetailUtils";
import type { FieldDef, Todo } from "@/types";
import { isActiveRequest, lifecycleFields } from "./changeRequest";

const STATUS_CHIP: Record<string, { color: "default" | "info" | "success" | "error" }> = {
  open: { color: "default" },
  in_progress: { color: "info" },
  resolved: { color: "success" },
  rejected: { color: "error" },
};

export function ChangeRequestStatusChip({ status }: { status: string }) {
  const { t } = useTranslation("common");
  return (
    <Chip
      size="small"
      variant="outlined"
      color={STATUS_CHIP[status]?.color ?? "default"}
      label={t(`todos.changeRequest.status.${status}`, { defaultValue: status })}
      sx={{ height: 20, fontSize: "0.7rem" }}
    />
  );
}

/** The fields a request names, with the value the card held when it was
 *  raised and the value proposed — plus the handler's note once closed. */
export function ChangeRequestDetails({ todo }: { todo: Todo }) {
  const { t } = useTranslation("common");
  const { types } = useMetamodel();
  const fieldLabel = useFieldLabel();
  const { fmt } = useCurrency();
  const fields = new Map<string, FieldDef>(
    [
      ...(types.find((ct) => ct.key === todo.card_type)?.fields_schema ?? []).flatMap(
        (s) => s.fields,
      ),
      ...lifecycleFields(t),
    ].map((f) => [f.key, f]),
  );
  const changes = Object.entries(todo.proposed_changes ?? {});

  const render = (key: string, value: unknown, redacted?: boolean) => {
    const field = fields.get(key);
    // A field removed from the type since the request was raised still shows
    // what was asked, as text.
    if (!field) return safeString(value) || "—";
    return (
      <FieldValue field={field} value={value} currencyFmt={fmt} canViewCosts={!redacted} />
    );
  };

  return (
    <Box sx={{ mt: 1 }}>
      {changes.length > 0 && (
        <Table size="small" aria-label={t("todos.changeRequest.fields")}>
          <TableHead>
            <TableRow>
              <TableCell>{t("todos.changeRequest.field")}</TableCell>
              <TableCell>{t("todos.changeRequest.from")}</TableCell>
              <TableCell>{t("todos.changeRequest.to")}</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {changes.map(([key, change]) => {
              const field = fields.get(key);
              return (
                <TableRow key={key}>
                  <TableCell>{field ? fieldLabel(field) : key}</TableCell>
                  <TableCell>{render(key, change.old, change.redacted)}</TableCell>
                  <TableCell>{render(key, change.new, change.redacted)}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
      {todo.resolution_note && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          {t("todos.changeRequest.noteBy", { name: todo.resolver_name ?? "" })}{" "}
          <LinkifiedText text={todo.resolution_note} />
        </Typography>
      )}
    </Box>
  );
}

type CloseMode = "resolve" | "reject";

/** Start / Resolve / Reject for the person handling the request — its
 *  assignee, or an `admin.todos` holder. Renders nothing for anyone else or
 *  once the request is closed. */
export function ChangeRequestActions({
  todo,
  onChanged,
}: {
  todo: Todo;
  onChanged: (todo: Todo) => void;
}) {
  const { t } = useTranslation("common");
  const user = useOptionalAuthUser();
  const { can } = usePermissions(user);
  const [mode, setMode] = useState<CloseMode | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const handles = !!user && (todo.assigned_to === user.id || can("admin.todos"));
  if (!handles || !isActiveRequest(todo)) return null;

  const run = async (call: () => Promise<Todo>) => {
    setBusy(true);
    setError("");
    try {
      onChanged(await call());
      setMode(null);
      setNote("");
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errors.generic"));
    } finally {
      setBusy(false);
    }
  };

  const start = () =>
    run(() => api.patch<Todo>(`/todos/${todo.id}`, { status: "in_progress" }));
  const close = () =>
    mode && run(() => api.post<Todo>(`/todos/${todo.id}/${mode}`, { note: note.trim() || null }));

  return (
    <Box sx={{ display: "flex", gap: 1, mt: 1, flexWrap: "wrap" }}>
      {error && !mode && (
        <Alert severity="error" onClose={() => setError("")} sx={{ width: "100%" }}>
          {error}
        </Alert>
      )}
      {todo.status === "open" && (
        <Button
          size="small"
          variant="outlined"
          disabled={busy}
          onClick={start}
          startIcon={<MaterialSymbol icon="play_arrow" size={16} />}
        >
          {t("todos.changeRequest.start")}
        </Button>
      )}
      <Button
        size="small"
        variant="contained"
        color="success"
        disabled={busy}
        onClick={() => setMode("resolve")}
        startIcon={<MaterialSymbol icon="check" size={16} />}
      >
        {t("todos.changeRequest.resolve")}
      </Button>
      <Button
        size="small"
        variant="outlined"
        color="error"
        disabled={busy}
        onClick={() => setMode("reject")}
        startIcon={<MaterialSymbol icon="close" size={16} />}
      >
        {t("todos.changeRequest.reject")}
      </Button>

      <Dialog open={mode !== null} onClose={() => setMode(null)} maxWidth="sm" fullWidth disableRestoreFocus>
        <DialogTitle>
          {mode === "reject"
            ? t("todos.changeRequest.rejectTitle")
            : t("todos.changeRequest.resolveTitle")}
        </DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {error}
            </Alert>
          )}
          {mode === "resolve" && (
            <Typography variant="body2" sx={{ mb: 2 }}>
              {t("todos.changeRequest.resolveHint", { card: todo.card_name ?? "" })}
            </Typography>
          )}
          <TextField
            autoFocus
            fullWidth
            multiline
            minRows={2}
            label={
              mode === "reject"
                ? t("todos.changeRequest.rejectReason")
                : t("todos.changeRequest.resolveNote")
            }
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setMode(null)}>{t("actions.cancel")}</Button>
          <Button
            variant="contained"
            color={mode === "reject" ? "error" : "success"}
            disabled={busy || (mode === "reject" && !note.trim())}
            onClick={close}
          >
            {mode === "reject"
              ? t("todos.changeRequest.reject")
              : t("todos.changeRequest.applyAndResolve")}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
