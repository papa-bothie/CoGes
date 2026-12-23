"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Truck } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { ErrorState } from "@/components/error-state";
import { Dropdown } from "@/components/kit/dropdown";
import { DeliveryStatusPill } from "@/components/sales/delivery-status";
import { SalesTabs } from "@/components/sales/sales-tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { usePermission } from "@/hooks/use-permission";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { displayNumber } from "@/lib/units";

type Note = Schemas["DeliveryNoteRead"];
type Status = Note["status"];

const t = labels.deliveries;
export const DELIVERY_FILTERS = [
  "all",
  "to_deliver",
  "in_transit",
  "delivered",
  "cancelled",
] as const;
type Filter = (typeof DELIVERY_FILTERS)[number];

function isFilter(value: string | null): value is Filter {
  return (DELIVERY_FILTERS as readonly string[]).includes(value ?? "");
}

/**
 * Liste des livraisons (ADR 0136) : « à livrer » en premier (ordre du serveur), filtres par
 * statut ; sur téléphone, « Partie en livraison » se touche depuis la ligne, en un geste.
 * « Livré » demande la date et le récepteur : il se fait depuis la fiche du bon.
 */
export function DeliveriesListView() {
  const table = useTableParams();
  const queryClient = useQueryClient();
  const canUpdate = usePermission("deliveries:update");
  const filterParam = table.get("status");
  const filter: Filter = isFilter(filterParam) ? filterParam : "all";
  const query = {
    status: filter === "all" ? undefined : [filter as Status],
    page_size: 100,
  };
  const notes = useQuery({
    queryKey: queryKeys.deliveries.list(query),
    queryFn: () => unwrap(api.GET("/api/v1/delivery-notes", { params: { query } })),
  });
  const start = useMutation({
    meta: { toastError: false },
    mutationFn: (noteId: string) =>
      unwrap(
        api.POST("/api/v1/delivery-notes/{note_id}/status", {
          params: { path: { note_id: noteId } },
          body: { status: "in_transit" },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.deliveries.all }),
    onError: (error) => toast.error(errorMessage(error)),
  });

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <SalesTabs current="deliveries" />
      <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
      {/* Cinq filtres : une liste (prompt 51, bloc L, ADR 0151). */}
      <div className="flex">
        <Dropdown
          variant="filter"
          rubrique="ventes"
          label={t.filters.label}
          value={filter === "all" ? null : filter}
          emptyOption={t.filters.all}
          options={DELIVERY_FILTERS.filter((value) => value !== "all").map((value) => ({
            value,
            label: t.filters[value],
          }))}
          onChange={(next) => table.setFilter("status", next)}
        />
      </div>

      {notes.isError ? (
        <ErrorState error={notes.error} onRetry={() => void notes.refetch()} />
      ) : notes.isPending ? (
        <Skeleton className="h-96 w-full rounded-carte" />
      ) : notes.data.items.length === 0 ? (
        <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
          <p className="font-bold">{t.empty}</p>
          <p className="mt-1 text-muted-foreground">{t.emptyHint}</p>
        </section>
      ) : (
        <section className="rounded-carte border border-border bg-card p-3 text-card-foreground">
          {notes.data.items.map((note) => (
            <div
              key={note.id}
              className="flex items-center gap-2 border-t border-filet py-2 first:border-t-0"
            >
              <Link
                href={`/sales/deliveries/${note.id}`}
                className="flex min-h-[72px] min-w-0 flex-1 items-center gap-3 rounded-mini px-2 hover:bg-muted"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-lg font-bold">
                    {note.recipient_name ?? note.customer_name ?? "—"}
                  </p>
                  <p className="text-muted-foreground">
                    {t.line(displayNumber(note.delivery_no), displayNumber(note.sale.sale_no))}
                  </p>
                  {note.district && (
                    <p className="text-sm text-muted-foreground">{note.district}</p>
                  )}
                </div>
                <DeliveryStatusPill status={note.status} />
                <ChevronRight className="size-5 shrink-0 text-muted-foreground" aria-hidden />
              </Link>
              {canUpdate && note.status === "to_deliver" && (
                <button
                  type="button"
                  disabled={start.isPending}
                  onClick={() => start.mutate(note.id)}
                  className="inline-flex min-h-12 items-center gap-2 rounded-champ border-2 border-input px-3 font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  <Truck className="size-5" aria-hidden />
                  <span className="max-sm:sr-only">{t.detail.start}</span>
                </button>
              )}
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
