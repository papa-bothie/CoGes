import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

export type QuoteStatus = Schemas["QuoteRead"]["status"];

/** Encres d'état (ADR 0056) : jamais une couleur seule, toujours le mot. */
const TONES: Record<QuoteStatus, string> = {
  draft: "bg-voile text-encre-2",
  sent: "bg-clients-teinte text-clients-encre",
  negotiating: "bg-stock-teinte text-stock-encre",
  accepted: "bg-ventes-teinte text-ventes-encre",
  refused: "bg-voile text-encre-2",
  expired: "bg-voile text-encre-2",
  converted: "bg-argent-teinte text-argent-encre",
};

export function QuoteStatusPill({
  status,
  className,
}: {
  status: QuoteStatus;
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
      {labels.quotes.status[status]}
    </span>
  );
}
