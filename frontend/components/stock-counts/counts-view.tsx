"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight, Loader2, Plus } from "lucide-react";
import Link from "next/link";

import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { LockedFeatureCard } from "@/components/locked-feature";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { Can } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { formatDate } from "@/lib/format";
import { labels } from "@/lib/labels";
import { displayNumber } from "@/lib/units";
import { cn } from "@/lib/utils";

import { useCanCountPlan, type StockCount } from "./shared";

const t = labels.stockCount;
const PAGE_SIZE = 20;

/**
 * Stock → Inventaire (prompt 54, bloc I, ADR 0157) : en commencer un, et l'historique. Sans
 * l'offre Business, la carte « Disponible avec Business » prend la place du bouton ; les
 * inventaires déjà faits restent lisibles.
 */
export function CountsView() {
  const allowed = useCanCountPlan();
  const counts = useInfiniteQuery({
    queryKey: queryKeys.stockCounts.list,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/stock-counts", {
          params: { query: { page: pageParam, page_size: PAGE_SIZE } },
        }),
      ),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page * last.page_size < last.total ? last.page + 1 : null),
  });
  const items = counts.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/products", label: labels.kit.nav.stock }} tone="stock" />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
          <p className="text-lg text-muted-foreground">{t.subtitle}</p>
        </div>
        {allowed && (
          <Can permission="inventory:count">
            <Link
              href="/inventory/counts/new"
              className={cn(
                "inline-flex min-h-[60px] items-center gap-2.5 rounded-bouton bg-stock px-[22px] text-[19px] font-bold text-primary-foreground",
                "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50",
              )}
            >
              <Plus className="size-6" aria-hidden />
              {t.create}
            </Link>
          </Can>
        )}
      </div>

      {allowed === false && (
        <LockedFeatureCard
          title={t.locked.title}
          description={t.locked.description}
          className="border border-border bg-card"
        />
      )}

      {counts.isError ? (
        <ErrorState error={counts.error} onRetry={() => void counts.refetch()} />
      ) : counts.isPending || allowed === undefined ? (
        <Skeleton className="h-64 w-full rounded-carte" />
      ) : items.length === 0 ? (
        allowed && (
          <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
            <p className="font-bold">{t.empty}</p>
          </section>
        )
      ) : (
        <>
          {!allowed && <p className="text-encre-2">{t.lockedNote}</p>}
          <section aria-label={t.list} className="rounded-carte border border-border bg-card p-2.5">
            <ul className="flex flex-col">
              {items.map((count) => (
                <li key={count.id}>
                  <CountRow count={count} />
                </li>
              ))}
            </ul>
          </section>
          {counts.hasNextPage && (
            <SecondaryAction
              onClick={() => void counts.fetchNextPage()}
              disabled={counts.isFetchingNextPage}
            >
              {counts.isFetchingNextPage && <Loader2 className="size-5 animate-spin" aria-hidden />}
              {labels.table.next}
            </SecondaryAction>
          )}
        </>
      )}
    </div>
  );
}

const STATUS_TONE = {
  open: "bg-stock-teinte text-stock-encre",
  validated: "bg-ventes-teinte text-ventes-encre",
  abandoned: "bg-voile text-encre-2",
} as const;

export function CountStatusTag({ status }: { status: StockCount["status"] }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-3 py-1 text-petit font-bold",
        STATUS_TONE[status],
      )}
    >
      {t.status[status]}
    </span>
  );
}

function CountRow({ count }: { count: StockCount }) {
  const { timeZone } = useCompanyLocale();
  return (
    <Link
      href={`/inventory/counts/${count.id}`}
      className="flex min-h-24 items-center gap-3 rounded-[18px] px-3.5 py-3 text-foreground outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      <span className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-libelle">{t.name(displayNumber(count.count_no))}</span>
          <CountStatusTag status={count.status} />
        </span>
        <span className="text-muted-foreground">
          {`${formatDate(count.opened_at, timeZone)} · ${t.place[count.place]} · ${
            count.category_names.join(", ") || t.allStock
          }`}
        </span>
        <span className="text-petit text-muted-foreground tabular-nums">
          {t.progress(count.counted_count, count.line_count)}
        </span>
      </span>
      <ChevronRight className="size-6 shrink-0 text-muted-foreground" aria-hidden />
    </Link>
  );
}
