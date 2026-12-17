"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeftRight } from "lucide-react";

import { FieldError } from "@/components/field-error";
import { Button } from "@/components/ui/button";
import { usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { IDEMPOTENCY_HEADER } from "@/lib/api/idempotency";
import { queryKeys } from "@/lib/api/queries/keys";
import type { ReserveOffer } from "@/lib/locations";
import { labels } from "@/lib/labels";
import { formatQty } from "@/lib/format";
import { qtyWithUnit } from "@/lib/units";
import type { Schemas } from "@/lib/api/schema";

const t = labels.depot.sale;

/**
 * Sous le refus du serveur (« Il n'en reste que 2 sacs au magasin. 30 sacs dans la
 * réserve. »), en un geste : sortir exactement le manque de la réserve, puis rejouer ce
 * que la caissière faisait (ADR 0148). Sans le droit de transférer : prévenir le gérant.
 * Le panier n'est jamais touché.
 */
export function ReserveOfferAction({
  offer,
  unit,
  onMoved,
}: {
  offer: ReserveOffer;
  unit: Schemas["ProductUnit"] | undefined;
  onMoved: () => void;
}) {
  const queryClient = useQueryClient();
  const places = useStockPlaces();
  const canTransfer = usePermission("inventory:transfer");
  const move = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/inventory/transfers", {
          body: {
            from_location_id: places.reserve!.id,
            to_location_id: places.store!.id,
            lines: [{ product_id: offer.productId, qty: offer.missing }],
            note: null,
          },
          // Un transfert par appui : une clé neuve, le serveur refuse un double appui rejoué.
          headers: { [IDEMPOTENCY_HEADER]: crypto.randomUUID() },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.stock.all });
      onMoved();
    },
  });

  if (!places.reserve || !places.store) return null;
  if (!canTransfer) {
    return <p className="mt-1 text-petit font-semibold text-stock-encre">{t.askManager}</p>;
  }
  const qty = unit ? qtyWithUnit(offer.missing, unit) : formatQty(offer.missing);
  return (
    <div className="mt-1.5 flex flex-col gap-1">
      <Button
        type="button"
        variant="stock"
        className="self-start"
        disabled={move.isPending}
        onClick={() => move.mutate()}
      >
        <ArrowLeftRight className="size-5" aria-hidden />
        {move.isPending ? t.moving : t.move(qty)}
      </Button>
      {move.isError && <FieldError message={errorMessage(move.error)} />}
    </div>
  );
}
