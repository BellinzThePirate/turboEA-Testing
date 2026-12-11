import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import CircularProgress from "@mui/material/CircularProgress";
import IconButton from "@mui/material/IconButton";
import Link from "@mui/material/Link";
import Tab from "@mui/material/Tab";
import Tabs from "@mui/material/Tabs";
import TextField from "@mui/material/TextField";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import LinkifiedText from "@/components/LinkifiedText";
import MaterialSymbol from "@/components/MaterialSymbol";
import { useOptionalAuthUser } from "@/hooks/AuthContext";
import { useApiQuery } from "@/hooks/useApiQuery";
import { useDateFormat } from "@/hooks/useDateFormat";
import { usePageSection } from "@/hooks/usePageTitle";
import { usePermissions } from "@/hooks/usePermissions";
import { todayIsoDate } from "@/lib/dates";
import { STATUS_COLORS } from "@/theme/tokens";
import type { ChangeRequest } from "@/types";
import ChangeRequestDialog from "./ChangeRequestDialog";
import {
  ChangeRequestActions,
  ChangeRequestDetails,
  ChangeRequestStatusChip,
} from "./ChangeRequestPanel";
import { isActiveRequest } from "./changeRequest";

type Scope = "assigned" | "requested" | "all";
type StatusFilter = "active" | "closed" | "any";

const SCOPES: Scope[] = ["assigned", "requested", "all"];

function isOverdue(request: ChangeRequest, today: string): boolean {
  return isActiveRequest(request) && !!request.due_date && request.due_date < today;
}

function matches(request: ChangeRequest, query: string): boolean {
  if (!query) return true;
  const q = query.toLowerCase();
  return [request.reason, request.card_name, request.requester_name, request.assignee_name].some(
    (text) => text?.toLowerCase().includes(q),
  );
}

/** One request: its card, reason, who asked whom, the values, the actions. */
export function ChangeRequestRow({
  request,
  onChanged,
  onDeleted,
  showCard = true,
}: {
  request: ChangeRequest;
  onChanged: (request: ChangeRequest) => void;
  onDeleted: (request: ChangeRequest) => void;
  showCard?: boolean;
}) {
  const { t } = useTranslation("common");
  const navigate = useNavigate();
  const { formatDate } = useDateFormat();
  const today = todayIsoDate();
  return (
    <Card variant="outlined" sx={{ mb: 1 }}>
      <CardContent sx={{ "&:last-child": { pb: 2 } }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
          <ChangeRequestStatusChip status={request.status} />
          {showCard && (
            <Link
              component="button"
              variant="subtitle2"
              onClick={() => navigate(`/cards/${request.card_id}`)}
            >
              {request.card_name ?? request.card_id}
            </Link>
          )}
          {request.due_date && (
            <Typography
              variant="caption"
              sx={{
                ml: "auto",
                ...(isOverdue(request, today)
                  ? { color: STATUS_COLORS.error, fontWeight: 600 }
                  : { color: "text.secondary" }),
              }}
            >
              {t("changeRequests.due", { date: formatDate(request.due_date) })}
            </Typography>
          )}
        </Box>
        <Typography variant="body2" sx={{ mt: 1 }}>
          <LinkifiedText text={request.reason} />
        </Typography>
        <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.5 }}>
          {t("changeRequests.requestedBy", { name: request.requester_name ?? "—" })}
          {" · "}
          {request.assignee_name
            ? t("changeRequests.assignedTo", { name: request.assignee_name })
            : t("changeRequests.unassigned")}
        </Typography>
        <ChangeRequestDetails request={request} />
        <ChangeRequestActions request={request} onChanged={onChanged} onDeleted={onDeleted} />
      </CardContent>
    </Card>
  );
}

/**
 * Change Requests: tickets asking for a card's fields or lifecycle dates to
 * change. Three lists — assigned to me, requested by me, and (for a
 * `change_requests.manage` holder) all — each filtered by Active / Closed and
 * a search box. `?id=` (the link a notification carries) pins that request
 * above the list.
 */
export default function ChangeRequestsPage() {
  const { t } = useTranslation("common");
  const user = useOptionalAuthUser();
  const { can } = usePermissions(user);
  const [params, setParams] = useSearchParams();
  const manager = can("change_requests.manage");
  const scopes = manager ? SCOPES : SCOPES.filter((s) => s !== "all");
  const requestedScope = params.get("scope") as Scope | null;
  const scope: Scope =
    requestedScope && scopes.includes(requestedScope) ? requestedScope : "assigned";
  const [status, setStatus] = useState<StatusFilter>("active");
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const selectedId = params.get("id");

  usePageSection(t(`changeRequests.tabs.${scope}`));

  const statusParam = status === "any" ? "" : `&status=${status}`;
  const { data, loading, error, refetch } = useApiQuery<ChangeRequest[]>(
    `/change-requests?scope=${scope}${statusParam}`,
  );
  const selected = useApiQuery<ChangeRequest>(
    selectedId ? `/change-requests/${selectedId}` : null,
    { keepPreviousData: false },
  );

  // Filtered on the raw input: the list is already in memory.
  const rows = useMemo(() => (data ?? []).filter((r) => matches(r, search)), [data, search]);

  const setScope = (next: Scope) => {
    const nextParams = new URLSearchParams(params);
    nextParams.set("scope", next);
    setParams(nextParams);
  };
  const clearSelected = () => {
    const nextParams = new URLSearchParams(params);
    nextParams.delete("id");
    setParams(nextParams);
  };
  const changed = () => {
    refetch();
    if (selectedId) selected.refetch();
  };
  const deleted = (request: ChangeRequest) => {
    if (request.id === selectedId) clearSelected();
    refetch();
  };

  return (
    <Box>
      <Box sx={{ display: "flex", alignItems: "center", mb: 2 }}>
        <Typography variant="h5" fontWeight={600}>
          {t("changeRequests.title")}
        </Typography>
        <Button
          variant="contained"
          sx={{ ml: "auto" }}
          startIcon={<MaterialSymbol icon="add" size={18} />}
          onClick={() => setCreating(true)}
        >
          {t("changeRequests.new")}
        </Button>
      </Box>

      {selectedId && (
        <Box sx={{ mb: 3 }}>
          <Box sx={{ display: "flex", alignItems: "center", mb: 1 }}>
            <Typography variant="subtitle2">{t("changeRequests.selected")}</Typography>
            <Tooltip title={t("changeRequests.closeSelected")}>
              <IconButton size="small" sx={{ ml: "auto" }} onClick={clearSelected}>
                <MaterialSymbol icon="close" size={18} />
              </IconButton>
            </Tooltip>
          </Box>
          {selected.error ? (
            <Alert severity="warning">{t("changeRequests.notFound")}</Alert>
          ) : selected.data ? (
            <ChangeRequestRow request={selected.data} onChanged={changed} onDeleted={deleted} />
          ) : (
            <CircularProgress size={20} />
          )}
        </Box>
      )}

      <Tabs value={scope} onChange={(_, v: Scope) => setScope(v)} sx={{ mb: 2 }}>
        {scopes.map((s) => (
          <Tab key={s} value={s} label={t(`changeRequests.tabs.${s}`)} />
        ))}
      </Tabs>

      <Box sx={{ display: "flex", gap: 2, mb: 2, flexWrap: "wrap", alignItems: "center" }}>
        <ToggleButtonGroup
          size="small"
          exclusive
          value={status}
          onChange={(_, v: StatusFilter | null) => v && setStatus(v)}
        >
          <ToggleButton value="active">{t("changeRequests.filter.active")}</ToggleButton>
          <ToggleButton value="closed">{t("changeRequests.filter.closed")}</ToggleButton>
          <ToggleButton value="any">{t("changeRequests.filter.any")}</ToggleButton>
        </ToggleButtonGroup>
        <TextField
          size="small"
          label={t("changeRequests.search")}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          sx={{ minWidth: 260 }}
        />
      </Box>

      {error ? (
        <Alert severity="error">{t("changeRequests.loadFailed")}</Alert>
      ) : loading && !data ? (
        <CircularProgress size={24} />
      ) : rows.length === 0 ? (
        <Typography color="text.secondary">{t("changeRequests.empty")}</Typography>
      ) : (
        rows.map((r) => (
          <ChangeRequestRow key={r.id} request={r} onChanged={changed} onDeleted={deleted} />
        ))
      )}

      {creating && (
        <ChangeRequestDialog
          open
          onClose={() => setCreating(false)}
          onCreated={() => {
            setScope("requested");
            refetch();
          }}
        />
      )}
    </Box>
  );
}
