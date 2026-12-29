"use client";

import { useQuery } from "@tanstack/react-query";
import { FileDown } from "lucide-react";
import { useState } from "react";

import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { Chip } from "@/components/kit/chip";
import { DownloadButton, saveResponse } from "@/components/spreadsheet-export";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { formatDateTime } from "@/lib/format";
import { labels } from "@/lib/labels";
import { displayNumber } from "@/lib/units";

import { AbandonButton, ValidateButton } from "./count-close";
import { CountEntry } from "./count-entry";
import { CountGaps } from "./count-gaps";
import { CountSheet } from "./count-sheet";
import { CountStatusTag } from "./counts-view";
import { CountProgress, useCanCountPlan, type CountLine } from "./shared";

const t = labels.stockCount;

/**
 * Un inventaire (prompt 54, bloc I, ADR 0157). Ouvert : compter (recherche, scanner, feuille
 * remplie) puis voir les écarts et valider. Fermé : ses écarts figés et son rapport.
 */
export function CountView({ countId }: { countId: string }) {
  const { timeZone } = useCompanyLocale();
  const table = useTableParams();
  const planAllows = useCanCountPlan();
  const canCount = usePermission("inventory:count");
  const canValidate = usePermission("inventory:validate_count");
  // L'article à recompter, choisi dans les écarts.
  const [picked, setPicked] = useState<CountLine | null>(null);
  const query = useQuery({
    queryKey: queryKeys.stockCounts.detail(countId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/stock-counts/{count_id}", { params: { path: { count_id: countId } } }),
      ),
    // À plusieurs, chacun voit avancer le comptage des autres.
    refetchInterval: (current) => (current.state.data?.status === "open" ? 15_000 : false),
  });

  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  const count = query.data;
  if (!count || planAllows === undefined) {
    return <Skeleton className="mx-auto h-96 w-full max-w-page rounded-carte" />;
  }

  const open = count.status === "open";
  const counting = open && planAllows && canCount;
  // Comptage sans la quantité attendue : seul celui qui valide voit les écarts d'avance.
  const canSeeGaps = !open || count.print_expected || canValidate;
  const view = counting && (table.get("view") !== "ecarts" || !canSeeGaps) ? "count" : "gaps";
  const closed = count.closed_at ? formatDateTime(count.closed_at, timeZone) : "";

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/inventory/counts", label: t.title }} fixed tone="stock" />
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="text-titre-page leading-[1.3] tracking-[-0.01em]">
            {t.name(displayNumber(count.count_no))}
          </h1>
          <CountStatusTag status={count.status} />
        </div>
        <p className="text-lg text-muted-foreground">
          {t.place[count.place]} · {count.category_names.join(", ") || t.allStock}
        </p>
        <p className="text-muted-foreground">
          {t.openedBy(formatDateTime(count.opened_at, timeZone), count.opened_by_name)}
          {!open &&
            ` · ${(count.status === "validated" ? t.closedBy : t.abandonedBy)(closed, count.closed_by_name ?? "")}`}
        </p>
        <CountProgress count={count} />
      </header>

      {open && !planAllows && (
        <p className="rounded-carte bg-stock-teinte px-5 py-4 font-semibold text-stock-encre">
          {t.lockedOpen}
        </p>
      )}

      {counting && canSeeGaps && (
        <div role="group" aria-label={t.tabs.label} className="flex flex-wrap gap-2.5">
          {(["count", "gaps"] as const).map((value) => (
            <Chip
              key={value}
              rubrique="stock"
              tone="plein"
              selected={view === value}
              onClick={() => table.setFilter("view", value === "gaps" ? "ecarts" : null)}
            >
              {t.tabs[value]}
            </Chip>
          ))}
        </div>
      )}

      {count.status === "validated" && (
        <DownloadButton
          icon={<FileDown className="size-5" aria-hidden />}
          download={async () =>
            saveResponse(
              await api.GET("/api/v1/stock-counts/{count_id}/report/pdf", {
                params: { path: { count_id: count.id } },
                parseAs: "blob",
              }),
              "rapport-inventaire.pdf",
            )
          }
        >
          {t.report}
        </DownloadButton>
      )}

      {view === "count" ? (
        <>
          <CountEntry count={count} picked={picked} onPicked={setPicked} />
          <CountSheet count={count} />
        </>
      ) : (
        canSeeGaps && (
          <CountGaps
            count={count}
            onRecount={
              counting
                ? (line) => {
                    setPicked(line);
                    table.setFilter("view", null);
                  }
                : undefined
            }
          />
        )
      )}

      {open && canValidate && (
        <div className="flex flex-wrap items-start gap-3 border-t border-filet pt-4">
          {planAllows && view === "gaps" && <ValidateButton count={count} />}
          <AbandonButton count={count} />
        </div>
      )}
    </div>
  );
}
