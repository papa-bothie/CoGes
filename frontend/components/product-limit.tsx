"use client";

import { useQuery } from "@tanstack/react-query";
import { Package } from "lucide-react";
import Link from "next/link";

import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

const t = labels.productLimit;

/** À partir de 90 % de la limite, l'écran Stock prévient (ADR 0162). */
const NEAR_LIMIT_PERCENT = 90;

/** Part utilisée, en pour cent entiers, arrondie vers le bas : 100 % veut dire « plein ». */
export function usedPercent(active: number, max: number): number {
  return Math.min(100, Math.floor((active * 100) / max));
}

/** « 312 articles sur 500 » et sa barre ; sans limite, le nombre seul. */
export function ProductUsage({ active, max }: { active: number; max: number | null }) {
  const text = t.usage(
    active,
    formatQty(String(active)),
    max === null ? null : formatQty(String(max)),
  );
  if (max === null) return <p className="mt-1 text-encre-2">{text}</p>;
  const percent = usedPercent(active, max);
  return (
    <div className="mt-1 flex max-w-sm flex-col gap-1.5">
      <p className="text-encre-2">{text}</p>
      <div
        role="progressbar"
        aria-label={text}
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
        className="h-3 overflow-hidden rounded-full bg-filet"
      >
        <span
          className={cn(
            "block h-full rounded-full",
            percent >= NEAR_LIMIT_PERCENT ? "bg-barre-sortie" : "bg-stock",
          )}
          style={{ width: `${percent}%` }}
        />
      </div>
      {active >= max && <p className="text-encre-2">{t.full}</p>}
    </div>
  );
}

/**
 * Rappel discret de l'écran Stock, au gérant seul (`GET /subscription` lui est réservé) :
 * la limite d'articles de l'offre est proche ou atteinte.
 */
export function ProductLimitNotice() {
  const { data } = useQuery({
    queryKey: queryKeys.subscription,
    queryFn: () => unwrap(api.GET("/api/v1/subscription")),
    refetchOnMount: "always",
  });
  const max = data?.max_products ?? null;
  if (!data || max === null || usedPercent(data.active_products, max) < NEAR_LIMIT_PERCENT) {
    return null;
  }
  return (
    <section
      role="status"
      className="flex flex-wrap items-center gap-3 rounded-carte border border-border bg-card px-4 py-3"
    >
      <Package className="size-6 shrink-0 text-stock-encre" aria-hidden />
      <p className="min-w-0 flex-[1_1_200px]">
        <span className="font-bold">
          {t.usage(
            data.active_products,
            formatQty(String(data.active_products)),
            formatQty(String(max)),
          )}
          .
        </span>{" "}
        <span className="text-muted-foreground">
          {data.active_products >= max ? t.full : t.near}
        </span>
      </p>
      <Link
        href="/settings/subscription"
        className="inline-flex min-h-cible items-center font-bold text-stock-encre underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {t.link}
      </Link>
    </section>
  );
}
