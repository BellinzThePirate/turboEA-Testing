import { useState } from "react";
import { useTranslation } from "react-i18next";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import CircularProgress from "@mui/material/CircularProgress";
import Typography from "@mui/material/Typography";
import MaterialSymbol from "@/components/MaterialSymbol";
import { useApiQuery } from "@/hooks/useApiQuery";
import ChangeRequestDialog from "@/features/change-requests/ChangeRequestDialog";
import { ChangeRequestRow } from "@/features/change-requests/ChangeRequestsPage";
import type { ChangeRequest } from "@/types";

interface Props {
  cardId: string;
  cardName: string;
  cardType: string;
}

/** A card's change requests, newest first, with a button to raise one. */
export default function ChangeRequestsTab({ cardId, cardName, cardType }: Props) {
  const { t } = useTranslation("common");
  const [creating, setCreating] = useState(false);
  const { data, loading, error, refetch } = useApiQuery<ChangeRequest[]>(
    `/cards/${cardId}/change-requests`,
  );

  return (
    <Box>
      <Box sx={{ display: "flex", justifyContent: "flex-end", mb: 2 }}>
        <Button
          size="small"
          variant="contained"
          startIcon={<MaterialSymbol icon="add" size={18} />}
          onClick={() => setCreating(true)}
        >
          {t("changeRequests.newShort")}
        </Button>
      </Box>
      {error ? (
        <Alert severity="error">{t("changeRequests.loadFailed")}</Alert>
      ) : loading && !data ? (
        <CircularProgress size={24} />
      ) : !data?.length ? (
        <Typography color="text.secondary">{t("changeRequests.empty")}</Typography>
      ) : (
        data.map((r) => (
          <ChangeRequestRow
            key={r.id}
            request={r}
            showCard={false}
            onChanged={refetch}
            onDeleted={refetch}
          />
        ))
      )}
      {creating && (
        <ChangeRequestDialog
          open
          card={{ id: cardId, name: cardName, type: cardType }}
          onClose={() => setCreating(false)}
          onCreated={refetch}
        />
      )}
    </Box>
  );
}
