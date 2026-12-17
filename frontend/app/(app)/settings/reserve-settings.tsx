"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Package } from "lucide-react";
import Link from "next/link";

import { FieldError } from "@/components/field-error";
import { BusinessBadge } from "@/components/locked-feature";
import { usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";

const t = labels.depot.settings;

/**
 * « Dépôt » dans Réglages → Boutique (prompt 49, F2, ADR 0148) : ce que ça change, et
 * l'activation (gérant, offre Business). Sans le droit, rien ne paraît ; sur Pro, le bloc
 * reste visible avec le badge « Business » et « Passer à Business » (amendement du
 * 17 décembre, comme l'import) ; repassée sur Pro, ce qui reste permis.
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
  const locked = !places.hasReserve && !places.canUseReserve;
  return (
    <section
      id="reserve"
      aria-labelledby="reserve-title"
      className="mt-6 flex scroll-mt-24 flex-col gap-3 rounded-carte border border-border bg-card p-carte"
    >
      <h2 id="reserve-title" className="flex flex-wrap items-center gap-2.5 text-titre-carte">
        <Package className="size-6 text-depot-encre" aria-hidden />
        {t.title}
        {locked && <BusinessBadge />}
      </h2>
      <p className="text-muted-foreground">{locked ? t.proText : t.text}</p>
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
        // Comme l'import verrouillé (ADR 0132) : visible, jamais « Activer », le chemin vers
        // l'offre par « Mon abonnement ».
        <Link
          href="/settings/subscription"
          className="inline-flex min-h-[54px] items-center gap-2 self-start rounded-champ bg-primary px-5 font-bold text-primary-foreground outline-none hover:bg-primary/90 focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {t.upgrade}
        </Link>
      )}
    </section>
  );
}
