"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Warehouse } from "lucide-react";
import Link from "next/link";

import { FieldError } from "@/components/field-error";
import { usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";

const t = labels.depot.settings;

/**
 * « Réserve » dans Réglages → Boutique (prompt 49, F2, ADR 0148) : ce que ça change, et
 * l'activation (gérant, offre Business). Sans le droit, rien ne paraît ; sans l'offre, le
 * lien vers les offres ; repassée sur Pro, ce qui reste permis.
 */
export function ReserveSettings() {
  const queryClient = useQueryClient();
  const isManager = usePermission("company:update");
  const places = useStockPlaces();
  const activate = useMutation({
    meta: { toastError: false },
    mutationFn: () => unwrap(api.POST("/api/v1/inventory/locations/reserve")),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: queryKeys.stock.all }),
  });

  if (!isManager || places.loading) return null;
  return (
    <section
      id="reserve"
      aria-labelledby="reserve-title"
      className="mt-6 flex scroll-mt-24 flex-col gap-3 rounded-carte border border-border bg-card p-carte"
    >
      <h2 id="reserve-title" className="flex items-center gap-2.5 text-titre-carte">
        <Warehouse className="size-6 text-stock" aria-hidden />
        {t.title}
      </h2>
      <p className="text-muted-foreground">{t.text}</p>
      {places.hasReserve ? (
        <p role="status" className="flex items-center gap-2 font-bold text-ventes-encre">
          <Check className="size-5" aria-hidden />
          {places.emptyOnly ? t.emptyOnly : t.active}
        </p>
      ) : places.canUseReserve ? (
        <>
          <button
            type="button"
            disabled={activate.isPending}
            onClick={() => activate.mutate()}
            className="inline-flex min-h-[54px] items-center gap-2 self-start rounded-champ bg-stock px-5 font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50"
          >
            {activate.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {activate.isPending ? t.activating : t.activate}
          </button>
          {activate.isError && <FieldError message={errorMessage(activate.error)} />}
        </>
      ) : (
        <p>
          {t.business}{" "}
          <Link href="/settings/subscription" className="font-bold text-stock-encre underline">
            {t.seeOffers}
          </Link>
        </p>
      )}
    </section>
  );
}
