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
import type { ChangeRequest, FieldDef } from "@/types";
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
      label={t(`changeRequests.status.${status}`, { defaultValue: status })}
      sx={{ height: 20, fontSize: "0.7rem" }}
    />
  );
}

/** The fields a request names, with the value the card held when it was
 *  raised and the value proposed — plus the handler's note once closed. */
export function ChangeRequestDetails({ request }: { request: ChangeRequest }) {
  const { t } = useTranslation("common");
  const { types } = useMetamodel();
  const fieldLabel = useFieldLabel();
  const { fmt } = useCurrency();
  const fields = new Map<string, FieldDef>(
    [
      ...(types.find((ct) => ct.key === request.card_type)?.fields_schema ?? []).flatMap(
        (s) => s.fields,
      ),
      ...lifecycleFields(t),
    ].map((f) => [f.key, f]),
  );
  const changes = Object.entries(request.proposed_changes ?? {});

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
        <Table size="small" aria-label={t("changeRequests.fields")}>
          <TableHead>
            <TableRow>
              <TableCell>{t("changeRequests.field")}</TableCell>
              <TableCell>{t("changeRequests.from")}</TableCell>
              <TableCell>{t("changeRequests.to")}</TableCell>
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
      {request.resolution_note && (
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          {t("changeRequests.noteBy", { name: request.resolver_name ?? "" })}{" "}
          <LinkifiedText text={request.resolution_note} />
        </Typography>
      )}
    </Box>
  );
}

type CloseMode = "resolve" | "reject";

/** Start / Resolve / Reject for the person handling the request — its
 *  assignee, or a `change_requests.manage` holder — and Withdraw for its
 *  requester while it is active (Delete, any time, for a manager). Renders
 *  nothing for anyone else. */
export function ChangeRequestActions({
  request,
  onChanged,
  onDeleted,
}: {
  request: ChangeRequest;
  onChanged: (request: ChangeRequest) => void;
  onDeleted?: (request: ChangeRequest) => void;
}) {
  const { t } = useTranslation("common");
  const user = useOptionalAuthUser();
  const { can } = usePermissions(user);
  const [mode, setMode] = useState<CloseMode | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const manager = can("change_requests.manage");
  const active = isActiveRequest(request);
  const handles = !!user && active && (request.assigned_to === user.id || manager);
  const withdraws = !!user && active && request.requested_by === user.id;
  const deletes = manager || withdraws;
  if (!handles && !(deletes && onDeleted)) return null;

  const run = async (call: () => Promise<ChangeRequest>) => {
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
    run(() =>
      api.patch<ChangeRequest>(`/change-requests/${request.id}`, { status: "in_progress" }),
    );
  const close = () =>
    mode &&
    run(() =>
      api.post<ChangeRequest>(`/change-requests/${request.id}/${mode}`, {
        note: note.trim() || null,
      }),
    );
  const remove = async () => {
    if (!onDeleted) return;
    if (!window.confirm(t(withdraws ? "changeRequests.withdrawConfirm" : "changeRequests.deleteConfirm")))
      return;
    setBusy(true);
    setError("");
    try {
      await api.delete(`/change-requests/${request.id}`);
      onDeleted(request);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errors.generic"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box sx={{ display: "flex", gap: 1, mt: 1, flexWrap: "wrap" }}>
      {error && !mode && (
        <Alert severity="error" onClose={() => setError("")} sx={{ width: "100%" }}>
          {error}
        </Alert>
      )}
      {handles && request.status === "open" && (
        <Button
          size="small"
          variant="outlined"
          disabled={busy}
          onClick={start}
          startIcon={<MaterialSymbol icon="play_arrow" size={16} />}
        >
          {t("changeRequests.start")}
        </Button>
      )}
      {handles && (
        <>
          <Button
            size="small"
            variant="contained"
            color="success"
            disabled={busy}
            onClick={() => setMode("resolve")}
            startIcon={<MaterialSymbol icon="check" size={16} />}
          >
            {t("changeRequests.resolve")}
          </Button>
          <Button
            size="small"
            variant="outlined"
            color="error"
            disabled={busy}
            onClick={() => setMode("reject")}
            startIcon={<MaterialSymbol icon="close" size={16} />}
          >
            {t("changeRequests.reject")}
          </Button>
        </>
      )}
      {deletes && onDeleted && (
        <Button
          size="small"
          disabled={busy}
          onClick={remove}
          startIcon={<MaterialSymbol icon="delete" size={16} />}
        >
          {withdraws ? t("changeRequests.withdraw") : t("changeRequests.delete")}
        </Button>
      )}

      <Dialog open={mode !== null} onClose={() => setMode(null)} maxWidth="sm" fullWidth disableRestoreFocus>
        <DialogTitle>
          {mode === "reject"
            ? t("changeRequests.rejectTitle")
            : t("changeRequests.resolveTitle")}
        </DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {error}
            </Alert>
          )}
          {mode === "resolve" && (
            <Typography variant="body2" sx={{ mb: 2 }}>
              {t("changeRequests.resolveHint", { card: request.card_name ?? "" })}
            </Typography>
          )}
          <TextField
            autoFocus
            fullWidth
            multiline
            minRows={2}
            label={
              mode === "reject"
                ? t("changeRequests.rejectReason")
                : t("changeRequests.resolveNote")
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
              ? t("changeRequests.reject")
              : t("changeRequests.applyAndResolve")}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
