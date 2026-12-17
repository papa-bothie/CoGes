import { Package, Store } from "lucide-react";

import { formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { placeIn, placeQty, type Place } from "@/lib/locations";
import type { Schemas } from "@/lib/api/schema";
import { cn } from "@/lib/utils";

/**
 * Une couleur par lieu (prompt 49, point 7 ; ADR 0148) : la boutique prend la couleur
 * principale, le dépôt son ambre à lui (`depot-*`), réservé à ce lieu et distinct de
 * l'orange des boutons du Stock. Jamais la couleur seule : toujours l'icône et le mot.
 */
export const PLACE_TONE = {
  store: {
    icon: Store,
    tint: "bg-ventes-teinte",
    ink: "text-ventes-encre",
    ring: "border-ventes-anneau",
  },
  reserve: {
    icon: Package,
    tint: "bg-depot-teinte",
    ink: "text-depot-encre",
    ring: "border-depot-anneau",
  },
} as const satisfies Record<Place, unknown>;

/** L'étiquette « Boutique » à côté du titre du Stock. */
export function StoreTag() {
  const tone = PLACE_TONE.store;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-petit font-bold",
        tone.tint,
        tone.ink,
        tone.ring,
      )}
    >
      <Store className="size-4" aria-hidden />
      {labels.depot.storeTag}
    </span>
  );
}

/**
 * « En boutique 8 · Au dépôt 30 · Total 38 » sur la fiche d'un article : chaque lieu avec
 * son icône et sa couleur.
 */
export function PlaceFigures({ line }: { line: Schemas["StockLine"] | null | undefined }) {
  return (
    <ul className="flex flex-wrap items-center gap-2 numeric">
      {(["store", "reserve"] as const).map((kind) => {
        const tone = PLACE_TONE[kind];
        const Icon = tone.icon;
        return (
          <li
            key={kind}
            className={cn(
              "inline-flex min-h-11 items-center gap-2 rounded-full border px-3.5 text-lg font-bold",
              tone.tint,
              tone.ink,
              tone.ring,
            )}
          >
            <Icon className="size-5" aria-hidden />
            {labels.depot.pill(placeIn(kind), formatQty(placeQty(line, kind)))}
          </li>
        );
      })}
      <li className="text-lg font-bold text-foreground">
        {labels.depot.total(formatQty(line?.qty_on_hand ?? "0"))}
      </li>
    </ul>
  );
}
