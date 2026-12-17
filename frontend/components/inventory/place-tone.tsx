import { Package, Store } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { Chip } from "@/components/kit/chip";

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
    picked: "border-ventes bg-ventes-teinte text-ventes-encre",
  },
  reserve: {
    icon: Package,
    tint: "bg-depot-teinte",
    ink: "text-depot-encre",
    ring: "border-depot-anneau",
    picked: "border-depot bg-depot-teinte text-depot-encre",
  },
} as const satisfies Record<Place, unknown>;

/** L'étiquette d'un lieu : son icône, sa couleur et son nom. */
export function PlaceTag({ place, children }: { place: Place; children: ReactNode }) {
  const tone = PLACE_TONE[place];
  const Icon = tone.icon;
  return (
    <span
      data-place={place}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-petit font-bold",
        tone.tint,
        tone.ink,
        tone.ring,
      )}
    >
      <Icon className="size-4" aria-hidden />
      {children}
    </span>
  );
}

/** L'étiquette « Boutique » à côté du titre du Stock. */
export function StoreTag() {
  return <PlaceTag place="store">{labels.depot.storeTag}</PlaceTag>;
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

/**
 * Puce d'un lieu (« Où ranger ce stock ? ») : son icône et, choisie, sa couleur (vert de
 * la boutique, ambre du dépôt), jamais l'orange des boutons du Stock.
 */
export function PlaceChip({
  place,
  selected,
  className,
  children,
  ...props
}: ComponentProps<"button"> & { place: Place; selected: boolean }) {
  const tone = PLACE_TONE[place];
  const Icon = tone.icon;
  return (
    <Chip
      selected={selected}
      data-place={place}
      className={cn(selected && tone.picked, className)}
      {...props}
    >
      <Icon className={cn("size-5 shrink-0", tone.ink)} aria-hidden />
      {children}
    </Chip>
  );
}
