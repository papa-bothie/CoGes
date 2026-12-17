"use client";

import { Package, Store } from "lucide-react";
import { useRef, type KeyboardEvent } from "react";

import { labels } from "@/lib/labels";
import type { Place } from "@/lib/locations";
import { cn } from "@/lib/utils";

const d = labels.depot;

/** Le choix de l'onglet : tout le stock, ou la vue d'un lieu. */
export type PlaceTab = "all" | Place;

export const PLACE_TABS: readonly PlaceTab[] = ["all", "store", "reserve"];

/**
 * Une couleur par lieu, tirée des jetons des rubriques (contraste AA vérifié en clair et en
 * sombre par le thème) : la boutique prend la couleur principale, le dépôt la teinte terre du
 * Stock. Jamais la couleur seule : toujours l'icône et le mot.
 */
export const PLACE_TONE = {
  store: {
    icon: Store,
    tint: "bg-ventes-teinte",
    ink: "text-ventes-encre",
    ring: "border-ventes-anneau",
    solid: "border-ventes",
  },
  reserve: {
    icon: Package,
    tint: "bg-stock-teinte",
    ink: "text-stock-encre",
    ring: "border-stock-anneau",
    solid: "border-stock",
  },
} as const;

export function placeTabId(tab: PlaceTab): string {
  return `stock-tab-${tab}`;
}

export const PLACE_PANEL_ID = "stock-place-panel";

/**
 * Les onglets « Tout · En boutique · Au dépôt » de l'écran Stock (prompt 49, amendement du
 * 17 décembre, point 6) : pleine largeur, collés en haut au défilement, chaque lieu avec son
 * icône, son nom, son nombre d'articles et sa pastille d'alerte ; flèches gauche et droite,
 * Début et Fin, comme une vraie barre d'onglets.
 */
export function StockPlaceTabs({
  value,
  onChange,
  counts,
  alerts,
}: {
  value: PlaceTab;
  onChange: (tab: PlaceTab) => void;
  /** Articles présents dans chaque lieu. */
  counts: Record<Place, number>;
  /** « À commander » sur « Tout », « À sortir du dépôt » sur « En boutique ». */
  alerts: { all: number; store: number };
}) {
  const refs = useRef<Partial<Record<PlaceTab, HTMLButtonElement | null>>>({});

  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = PLACE_TABS.indexOf(value);
    const target =
      event.key === "ArrowRight"
        ? PLACE_TABS[(index + 1) % PLACE_TABS.length]
        : event.key === "ArrowLeft"
          ? PLACE_TABS[(index + PLACE_TABS.length - 1) % PLACE_TABS.length]
          : event.key === "Home"
            ? PLACE_TABS[0]
            : event.key === "End"
              ? PLACE_TABS[PLACE_TABS.length - 1]
              : undefined;
    if (!target) return;
    event.preventDefault();
    onChange(target);
    refs.current[target]?.focus();
  };

  return (
    <div className="sticky top-0 z-20 -mx-1 bg-background px-1 pt-1 pb-2">
      <div
        role="tablist"
        aria-label={d.tabs.label}
        onKeyDown={move}
        className="grid grid-cols-[minmax(64px,auto)_1fr_1fr] gap-2"
      >
        {PLACE_TABS.map((tab) => {
          const selected = tab === value;
          const alert = tab === "all" ? alerts.all : tab === "store" ? alerts.store : 0;
          const alertText = tab === "all" ? d.tabs.toOrder : d.tabs.toMove;
          if (tab === "all") {
            return (
              <button
                key={tab}
                ref={(node) => {
                  refs.current[tab] = node;
                }}
                id={placeTabId(tab)}
                type="button"
                role="tab"
                aria-selected={selected}
                aria-controls={PLACE_PANEL_ID}
                aria-label={alert > 0 ? `${d.tabs.all}, ${alert} ${d.tabs.toOrder}` : d.tabs.all}
                tabIndex={selected ? 0 : -1}
                onClick={() => onChange(tab)}
                className={cn(
                  "relative flex min-h-14 items-center justify-center rounded-champ border-2 px-3 font-bold",
                  "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                  selected
                    ? "border-foreground bg-card text-foreground"
                    : "border-border bg-card text-muted-foreground hover:bg-muted",
                )}
              >
                {d.tabs.all}
                {alert > 0 && <AlertDot count={alert} className="bg-depenses" />}
              </button>
            );
          }
          const tone = PLACE_TONE[tab];
          const Icon = tone.icon;
          const name = tab === "store" ? d.inStore : d.inReserve;
          return (
            <button
              key={tab}
              ref={(node) => {
                refs.current[tab] = node;
              }}
              id={placeTabId(tab)}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={PLACE_PANEL_ID}
              aria-label={d.tabs.name(name, counts[tab], alert, alertText)}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange(tab)}
              className={cn(
                // À 360 px, le nom passe sous l'icône : jamais coupé.
                "relative flex min-h-14 min-w-0 flex-col items-start gap-0.5 rounded-champ border-2 px-3 py-2 text-left sm:flex-row sm:items-center sm:gap-2.5",
                "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                selected
                  ? cn(tone.tint, tone.ink, tone.solid)
                  : cn("bg-card text-foreground hover:bg-muted", tone.ring),
              )}
            >
              <Icon className={cn("size-6 shrink-0", tone.ink)} aria-hidden />
              <span className="flex min-w-0 flex-col leading-tight">
                <span className="font-extrabold">{name}</span>
                <span className={cn("text-petit", selected ? tone.ink : "text-muted-foreground")}>
                  {d.tabs.count(counts[tab])}
                </span>
              </span>
              {alert > 0 && <AlertDot count={alert} className="bg-stock" />}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** La pastille d'alerte, en coin : le nombre seul, le nom accessible le dit en mots. */
function AlertDot({ count, className }: { count: number; className: string }) {
  return (
    <span
      aria-hidden
      className={cn(
        "absolute -top-2 -right-1.5 inline-flex min-w-6 items-center justify-center rounded-full px-1.5 text-sm font-bold numeric text-primary-foreground",
        className,
      )}
    >
      {count}
    </span>
  );
}
