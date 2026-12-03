"use client";

import { Lock } from "lucide-react";
import Link from "next/link";

import { useMe } from "@/hooks/use-me";
import { labels } from "@/lib/labels";
import { SELL_NAV, visibleChildren } from "@/lib/navigation";
import { cn } from "@/lib/utils";

const t = labels.quotes.tabs;

export type SalesTab = "sales" | "quotes" | "deliveries";

/**
 * « Ventes · Devis · Livraisons » en tête de la rubrique Vendre, caisse comprise (ADR 0136) :
 * les sous-entrées de « Vendre » dans `lib/navigation.ts` ; les cinq onglets de la maquette v2
 * ne changent pas. Sur la caisse (`current` absent), aucun onglet n'est marqué. Chaque lien suit le droit exact de son écran ; sur Pro,
 * « Devis » garde un cadenas et mène à l'invitation à passer à Business.
 */
export function SalesTabs({ current }: { current?: SalesTab }) {
  const { data: me } = useMe();
  // Les entrées viennent du menu (`lib/navigation.ts`) : une seule source pour les droits.
  const tabs = visibleChildren(
    SELL_NAV,
    me?.permissions,
    me === undefined ? undefined : (me.plan?.features ?? []),
  );
  if (tabs.length < 2) return null;

  return (
    <nav aria-label={t.label} className="flex gap-1 rounded-champ bg-muted p-1">
      {tabs.map((tab) => (
        <Link
          key={tab.key}
          href={tab.href}
          aria-current={tab.key === current ? "page" : undefined}
          className={cn(
            "inline-flex min-h-12 flex-1 items-center justify-center gap-1.5 rounded-mini px-4 text-lg font-bold",
            "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
            tab.key === current
              ? "bg-card text-ventes-encre shadow-sm"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {tab.label}
          {tab.locked && (
            <Lock className="size-4" aria-label={labels.settingsScreens.locked.badge} />
          )}
        </Link>
      ))}
    </nav>
  );
}
