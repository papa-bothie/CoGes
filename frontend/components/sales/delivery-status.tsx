import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

export type DeliveryStatus = Schemas["DeliveryNoteRead"]["status"];

const TONES: Record<DeliveryStatus, string> = {
  to_deliver: "bg-stock-teinte text-stock-encre",
  in_transit: "bg-clients-teinte text-clients-encre",
  delivered: "bg-ventes-teinte text-ventes-encre",
  cancelled: "bg-voile text-encre-2",
};

export function DeliveryStatusPill({
  status,
  className,
}: {
  status: DeliveryStatus;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center justify-center rounded-full px-3 py-1.5 text-sm font-bold",
        TONES[status],
        className,
      )}
    >
      {labels.deliveries.status[status]}
    </span>
  );
}

export type SaleDeliveryState = NonNullable<Schemas["SaleRead"]["delivery_state"]>;

const STATE_TONES: Record<SaleDeliveryState, string> = {
  not_delivered: "bg-stock-teinte text-stock-encre",
  partial: "bg-clients-teinte text-clients-encre",
  delivered: "bg-ventes-teinte text-ventes-encre",
};

/** État de livraison d'une vente (ADR 0139) : rien sans bon de livraison vivant. */
export function SaleDeliveryPill({
  state,
  className,
}: {
  state: SaleDeliveryState | null | undefined;
  className?: string;
}) {
  if (!state) return null;
  return (
    <span
      className={cn(
        "inline-flex items-center justify-center rounded-full px-3 py-1.5 text-sm font-bold",
        STATE_TONES[state],
        className,
      )}
    >
      {labels.deliveries.saleState[state]}
    </span>
  );
}
