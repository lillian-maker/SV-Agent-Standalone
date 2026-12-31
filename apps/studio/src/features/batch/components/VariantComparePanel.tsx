import { X } from "lucide-react";
import { useEffect } from "react";
import { Link } from "react-router-dom";

import type { BatchCreateOutput } from "../../../api/types";
import { SecondaryButton } from "../../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../../components/ui/Card";
import { DataTable, type DataTableColumn } from "../../../components/ui/DataTable";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { useI18n } from "../../../i18n/useI18n";
import type { BatchMessages } from "../messages";
import { resolveVariantStatus } from "../statusMap";

type VariantItem = BatchCreateOutput["variants"][number];

export interface VariantComparePanelProps {
  variants: VariantItem[];
  m: BatchMessages;
  onClose: () => void;
}

export function VariantComparePanel({ variants, m, onClose }: VariantComparePanelProps) {
  const { locale } = useI18n();
  const numFmt = new Intl.NumberFormat(locale);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const columns: DataTableColumn<VariantItem>[] = [
    { key: "label", header: m.compareColLabel, render: (v) => v.label },
    {
      key: "status",
      header: m.compareColStatus,
      render: (v) => {
        const st = resolveVariantStatus(v.status, m);
        return <StatusBadge variant={st.variant}>{st.label}</StatusBadge>;
      },
    },
    { key: "ratio", header: m.compareColRatio, render: (v) => v.aspect_ratio },
    {
      key: "settled",
      header: m.compareColSettled,
      numeric: true,
      render: (v) => `${numFmt.format(v.credits_settled)} ${m.batchCreditsUnit}`,
    },
    {
      key: "reserved",
      header: m.compareColReserved,
      numeric: true,
      render: (v) => `${numFmt.format(v.credits_reserved)} ${m.batchCreditsUnit}`,
    },
    {
      key: "ready",
      header: m.compareColReady,
      render: (v) => (
        <div className="flex items-center gap-sm">
          <StatusBadge variant={v.delivery_envelope_ready ? "success" : "neutral"}>
            {v.delivery_envelope_ready ? m.compareReadyYes : m.compareReadyNo}
          </StatusBadge>
          <Link
            to={`/projects/${encodeURIComponent(v.project_id)}`}
            className="text-label-sm font-medium text-primary no-underline hover:underline"
          >
            {m.openWorkspaceLink}
          </Link>
        </div>
      ),
    },
  ];

  return (
    <Card data-testid="batch-compare-panel">
      <CardHeader>
        <CardTitle>{m.compareTitle}</CardTitle>
        <SecondaryButton size="sm" onClick={onClose} data-testid="batch-compare-close-btn">
          <X className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{m.compareCloseBtn}</span>
        </SecondaryButton>
      </CardHeader>
      <CardContent>
        <DataTable
          columns={columns}
          rows={variants}
          getRowKey={(v) => v.project_id}
          caption={m.compareTitle}
        />
      </CardContent>
    </Card>
  );
}
