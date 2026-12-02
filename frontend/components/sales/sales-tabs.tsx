"use client";

import { Lock } from "lucide-react";
import Link from "next/link";

import { useMe } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { labels } from "@/lib/labels";
import { hasFeature } from "@/lib/offres";
import { cn } from "@/lib/utils";

const t = labels.quotes.tabs;

export type SalesTab = "sales" | "quotes" | "deliveries";

/**
 * « Ventes · Devis · Livraisons » en tête de la rubrique Vendre (ADR 0136) : les cinq onglets de la
 * maquette v2 ne changent pas. Chaque lien suit le droit exact de son écran ; sur Pro,
 * « Devis » garde un cadenas et mène à l'invitation à passer à Business.
 */
export function SalesTabs({ current }: { current: SalesTab }) {
  const { data: me } = useMe();
  const canSales = usePermission("sales:read");
  const canQuotes = usePermission("quotes:read");
  const canDeliveries = usePermission("deliveries:read");
  const tabs: { key: SalesTab; href: string; label: string; locked?: boolean }[] = [];
  if (canSales) tabs.push({ key: "sales", href: "/sales", label: t.sales });
  if (canQuotes)
    tabs.push({
      key: "quotes",
      href: "/sales/quotes",
      label: t.quotes,
      locked: me !== undefined && !hasFeature(me.plan?.features, "quotes"),
    });
  if (canDeliveries)
    tabs.push({ key: "deliveries", href: "/sales/deliveries", label: t.deliveries });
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
