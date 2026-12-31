import { ArrowDown, ArrowUp, ArrowUpDown, Inbox } from "lucide-react";
import type { ReactNode } from "react";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { EmptyStateBlock } from "./EmptyStateBlock";
import { SkeletonCard } from "./SkeletonCard";

export type SortDirection = "asc" | "desc";

export interface DataTableColumn<T> {
  key: string;
  header: string;
  numeric?: boolean;
  sortable?: boolean;
  render: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  getRowKey: (row: T) => string;
  caption: string;
  isHighlighted?: (row: T) => boolean;
  loading?: boolean;
  sortKey?: string;
  sortDirection?: SortDirection;
  onSort?: (key: string) => void;
  emptyTitle?: string;
  emptyDescription?: string;
  className?: string;
}

/**
 * Porcelain data table (06-component-inventory.md §2).
 * Supports sortable headers (aria-sort), tabular-nums numeric columns, loading skeleton, and empty state.
 */
export function DataTable<T>({
  columns,
  rows,
  getRowKey,
  caption,
  isHighlighted,
  loading = false,
  sortKey,
  sortDirection = "asc",
  onSort,
  emptyTitle,
  emptyDescription,
  className,
}: DataTableProps<T>) {
  const { t } = useI18n();

  if (loading) {
    return <SkeletonCard variant="table" className={className} />;
  }

  if (rows.length === 0) {
    return (
      <div className={cn("rounded-xl border border-border bg-surface shadow-card", className)}>
        <EmptyStateBlock
          icon={Inbox}
          title={emptyTitle ?? t("common.tableEmptyTitle")}
          description={emptyDescription ?? t("common.tableEmptyDescription")}
        />
      </div>
    );
  }

  return (
    <div className={cn("w-full overflow-x-auto", className)}>
      <table className="w-full border-collapse text-label text-on-surface-body">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((col) => {
              const isSorted = sortKey === col.key;
              const ariaSort = col.sortable
                ? isSorted
                  ? sortDirection === "asc"
                    ? "ascending"
                    : "descending"
                  : "none"
                : undefined;

              return (
                <th
                  key={col.key}
                  scope="col"
                  aria-sort={ariaSort}
                  className={cn(
                    "border-b border-border-strong px-well-py py-2.5 text-label-sm font-semibold whitespace-nowrap text-on-surface-body",
                    col.numeric ? "text-right" : "text-left",
                  )}
                >
                  {col.sortable && onSort ? (
                    <button
                      type="button"
                      onClick={() => onSort(col.key)}
                      className={cn(
                        "inline-flex items-center gap-xs border-0 bg-transparent p-0 text-label-sm font-semibold text-on-surface-body cursor-pointer hover:text-primary focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
                        col.numeric && "flex-row-reverse",
                      )}
                    >
                      <span>{col.header}</span>
                      {isSorted ? (
                        sortDirection === "asc" ? (
                          <ArrowUp className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        )
                      ) : (
                        <ArrowUpDown className="h-3.5 w-3.5 text-on-surface-muted" aria-hidden="true" />
                      )}
                    </button>
                  ) : (
                    col.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const highlighted = isHighlighted?.(row) ?? false;
            return (
              <tr key={getRowKey(row)} className={cn(highlighted && "bg-primary-soft")}>
                {columns.map((col) => (
                  <td
                    key={col.key}
                    className={cn(
                      "border-b border-border px-well-py py-3 align-middle",
                      col.numeric && "text-right whitespace-nowrap tabular-nums",
                      highlighted ? "text-on-surface" : "text-on-surface-body",
                    )}
                  >
                    {col.render(row)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
