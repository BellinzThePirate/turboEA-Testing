import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import Alert from "@mui/material/Alert";
import Autocomplete from "@mui/material/Autocomplete";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { api } from "@/api/client";
import CardPicker, { type CardOption } from "@/components/CardPicker";
import { DateField } from "@/components/DateField";
import { useApiQuery } from "@/hooks/useApiQuery";
import { useCalculatedFields } from "@/hooks/useCalculatedFields";
import { useCurrency } from "@/hooks/useCurrency";
import { useMetamodel } from "@/hooks/useMetamodel";
import { useFieldLabel, useTypeLabel } from "@/hooks/useResolveLabel";
import {
  FieldEditor,
  FieldValue,
  isWriteLockedField,
} from "@/features/cards/sections/cardDetailUtils";
import type { Card, ChangeRequest, DocumentUserRef, FieldDef } from "@/types";
import { lifecycleFields, requestableValues, sameValue } from "./changeRequest";

interface Props {
  open: boolean;
  onClose: () => void;
  onCreated: (request: ChangeRequest) => void;
  /** The card the request is about. When given, type and card are fixed.
   *  Read once: mount the dialog while it is open, so every opening starts
   *  from an empty form. */
  card?: CardOption | null;
}

/**
 * Raise a change request: pick a card type and a card, the fields to change
 * and the value proposed for each, give the reason and whom to ask. The
 * server checks every value the way the card editor would and records the
 * card's current value beside it; whoever handles the request applies it.
 */
export default function ChangeRequestDialog({ open, onClose, onCreated, card: fixedCard }: Props) {
  const { t } = useTranslation(["common", "cards"]);
  const { types } = useMetamodel();
  const typeLabel = useTypeLabel();
  const fieldLabel = useFieldLabel();
  const { isCalculated } = useCalculatedFields();
  const { fmt, symbol } = useCurrency();

  const [typeKey, setTypeKey] = useState(fixedCard?.type ?? "");
  const [card, setCard] = useState<CardOption | null>(fixedCard ?? null);
  const [fieldKeys, setFieldKeys] = useState<string[]>([]);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [reason, setReason] = useState("");
  const [assignee, setAssignee] = useState("");
  const [dueDate, setDueDate] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const { data: cardData } = useApiQuery<Card>(card ? `/cards/${card.id}` : null, {
    keepPreviousData: false,
  });
  const current = useMemo(() => requestableValues(cardData), [cardData]);
  // Only people who manage change requests can be assigned one. The server
  // refuses anyone else.
  const { data: assignees } = useApiQuery<DocumentUserRef[]>("/change-requests/assignees");

  const cardType = types.find((ct) => ct.key === typeKey);
  // Only the fields a person may type into: never a read-only, calculated or
  // extension-locked one, nor one the metamodel keeps out of change requests
  // (the server refuses those too) — then the lifecycle dates.
  const fields = useMemo<FieldDef[]>(
    () => [
      ...(cardType?.fields_schema ?? [])
        .flatMap((section) => section.fields)
        .filter(
          (f) => !isWriteLockedField(f) && !isCalculated(typeKey, f.key) && !f.noChangeRequests,
        ),
      ...(cardType ? lifecycleFields(t) : []),
    ],
    [cardType, typeKey, isCalculated, t],
  );
  const fieldByKey = useMemo(() => new Map(fields.map((f) => [f.key, f])), [fields]);

  const chooseType = (key: string) => {
    setTypeKey(key);
    setCard(null);
    setFieldKeys([]);
    setValues({});
  };

  const chooseCard = (next: CardOption | null) => {
    setCard(next);
    setFieldKeys([]);
    setValues({});
  };

  const chooseFields = (keys: string[]) => {
    setFieldKeys(keys);
    // A field starts from the card's value, so the person edits rather than
    // retypes it; a field dropped from the list loses its proposed value.
    setValues((prev) =>
      Object.fromEntries(keys.map((k) => [k, k in prev ? prev[k] : current[k]])),
    );
  };

  const unchanged = fieldKeys.every((k) => sameValue(values[k], current[k]));
  const canSubmit = !!card && fieldKeys.length > 0 && !!reason.trim() && !unchanged && !saving;

  const submit = async () => {
    if (!card || !canSubmit) return;
    setSaving(true);
    setError("");
    try {
      const payload: Record<string, unknown> = {
        reason: reason.trim(),
        proposed_changes: Object.fromEntries(fieldKeys.map((k) => [k, values[k] ?? null])),
      };
      if (assignee) payload.assigned_to = assignee;
      if (dueDate) payload.due_date = dueDate;
      const created = await api.post<ChangeRequest>(`/cards/${card.id}/change-requests`, payload);
      onCreated(created);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("errors.generic"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>{t("changeRequests.new")}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {error && (
            <Alert severity="error" onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Box sx={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: 2 }}>
            <TextField
              select
              size="small"
              label={t("changeRequests.cardType")}
              value={typeKey}
              onChange={(e) => chooseType(e.target.value)}
              disabled={!!fixedCard}
            >
              {types
                .filter((ct) => !ct.is_hidden || ct.key === typeKey)
                .map((ct) => (
                  <MenuItem key={ct.key} value={ct.key}>
                    {typeLabel(ct)}
                  </MenuItem>
                ))}
            </TextField>
            <CardPicker
              types={typeKey || undefined}
              value={card}
              onChange={chooseCard}
              enabled={!!typeKey && !fixedCard}
              disabled={!typeKey || !!fixedCard}
              size="small"
              label={t("changeRequests.card")}
            />
          </Box>

          <Autocomplete
            multiple
            size="small"
            // Fields start from the card's values, so wait for them.
            disabled={!cardData}
            options={fields.map((f) => f.key)}
            value={fieldKeys}
            onChange={(_, keys) => chooseFields(keys)}
            getOptionLabel={(key) => {
              const field = fieldByKey.get(key);
              return field ? fieldLabel(field) : key;
            }}
            renderInput={(params) => (
              <TextField {...params} label={t("changeRequests.fields")} />
            )}
          />

          {fieldKeys.map((key) => {
            const field = fieldByKey.get(key);
            if (!field) return null;
            return (
              <Box
                key={key}
                sx={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: 2,
                  alignItems: "center",
                }}
              >
                <Box>
                  <Typography variant="caption" color="text.secondary">
                    {t("changeRequests.currentValue", { field: fieldLabel(field) })}
                  </Typography>
                  <FieldValue field={field} value={current[key]} currencyFmt={fmt} />
                </Box>
                <FieldEditor
                  field={field}
                  value={values[key]}
                  onChange={(v) => setValues((prev) => ({ ...prev, [key]: v }))}
                  currencySymbol={symbol}
                />
              </Box>
            );
          })}

          <TextField
            label={t("changeRequests.reason")}
            placeholder={t("changeRequests.reasonHint")}
            multiline
            minRows={2}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <Box sx={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 2 }}>
            <Autocomplete
              size="small"
              options={assignees ?? []}
              getOptionLabel={(u) => u.display_name}
              value={assignees?.find((u) => u.id === assignee) ?? null}
              onChange={(_, u) => setAssignee(u?.id ?? "")}
              renderInput={(params) => (
                <TextField
                  {...params}
                  label={t("cards:todos.assignTo")}
                  helperText={t("changeRequests.assigneeHint")}
                />
              )}
            />
            <DateField
              size="small"
              label={t("cards:todos.dueDate")}
              value={dueDate}
              onChange={setDueDate}
            />
          </Box>
          {card && fieldKeys.length > 0 && unchanged && (
            <Typography variant="caption" color="text.secondary">
              {t("changeRequests.nothingChanged")}
            </Typography>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t("actions.cancel")}</Button>
        <Button variant="contained" disabled={!canSubmit} onClick={submit}>
          {t("changeRequests.submit")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
