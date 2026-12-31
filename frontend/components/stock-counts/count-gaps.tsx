"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useMemo, useState } from "react";

import { ErrorState } from "@/components/error-state";
import { PlaceTag } from "@/components/inventory/place-tone";
import { CategoryFilter } from "@/components/kit/category-filter";
import { Chip } from "@/components/kit/chip";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { useCategories } from "@/lib/api/queries/categories";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

import { gapInk, gapText, type CountLine, type StockCount } from "./shared";

const t = labels.stockCount;
const g = t.gaps;
const FILTERS = ["gap", "uncounted", "all"] as const;
const PAGE_SIZE = 50;

/**
 * « Attendu · Compté · Écart », le plus gros écart d'abord. Les valeurs ne viennent du
 * serveur que pour qui voit les prix d'achat (ADR 0137).
 */
export function CountGaps({
  count,
  onRecount,
}: {
  count: StockCount;
  /** Toucher une ligne pour la recompter (inventaire ouvert). */
  onRecount?: (line: CountLine) => void;
}) {
  const { currency } = useCompanyLocale();
  const categories = useCategories();
  const [show, setShow] = useState<(typeof FILTERS)[number]>("gap");
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const query = {
    show,
    sort: "gap_value" as const,
    category_id: categoryId ?? undefined,
    page_size: PAGE_SIZE,
  };
  const lines = useInfiniteQuery({
    queryKey: queryKeys.stockCounts.lines(count.id, { ...query, infinite: true }),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/stock-counts/{count_id}/lines", {
          params: { path: { count_id: count.id }, query: { ...query, page: pageParam } },
        }),
      ),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page * last.page_size < last.total ? last.page + 1 : null),
  });
  const items = lines.data?.pages.flatMap((page) => page.items) ?? [];
  const totals = lines.data?.pages[0]?.totals;
  const scope = useMemo(
    () =>
      (categories.data ?? []).filter(
        (category) => count.category_ids.length === 0 || count.category_ids.includes(category.id),
      ),
    [categories.data, count.category_ids],
  );

  return (
    <section aria-label={g.title} className="flex flex-col gap-4">
      {totals && <Totals totals={totals} currency={currency} />}
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label={g.filters} className="flex flex-wrap gap-2">
          {FILTERS.map((value) => (
            <Chip
              key={value}
              rubrique="stock"
              selected={show === value}
              onClick={() => setShow(value)}
            >
              {value === "all"
                ? g.all
                : value === "gap"
                  ? g.gap(totals?.gap_count ?? 0)
                  : g.uncounted(count.line_count - count.counted_count)}
            </Chip>
          ))}
        </div>
        {scope.length > 1 && (
          <CategoryFilter categories={scope} value={categoryId} onChange={setCategoryId} />
        )}
      </div>

      {lines.isError ? (
        <ErrorState error={lines.error} onRetry={() => void lines.refetch()} />
      ) : lines.isPending ? (
        <Skeleton className="h-64 w-full rounded-carte" />
      ) : items.length === 0 ? (
        <p className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg font-bold">
          {show === "gap" && !categoryId ? g.none : g.noneListed}
        </p>
      ) : (
        <ul className="flex flex-col rounded-carte border border-border bg-card p-2.5">
          {items.map((line) => (
            <li key={line.id} className="border-t border-filet first:border-t-0">
              <GapRow
                line={line}
                both={count.place === "both"}
                currency={currency}
                onRecount={onRecount}
              />
            </li>
          ))}
        </ul>
      )}
      {lines.hasNextPage && (
        <SecondaryAction
          onClick={() => void lines.fetchNextPage()}
          disabled={lines.isFetchingNextPage}
        >
          {lines.isFetchingNextPage && <Loader2 className="size-5 animate-spin" aria-hidden />}
          {labels.table.next}
        </SecondaryAction>
      )}
    </section>
  );
}

function Totals({ totals, currency }: { totals: Schemas["StockCountTotals"]; currency: string }) {
  const cells = [
    [g.missing, totals.missing_count, totals.missing_value, "text-depenses-encre"],
    [g.surplus, totals.surplus_count, totals.surplus_value, "text-stock-encre"],
  ] as const;
  return (
    <div className="flex flex-col gap-2">
      <dl className="grid grid-cols-2 gap-3">
        {cells.map(([label, articles, value, ink]) => (
          <div key={label} className="rounded-carte border border-border bg-card px-4 py-3">
            <dt className="font-bold">{label}</dt>
            <dd className={cn("text-lg font-extrabold numeric", ink)}>{g.articles(articles)}</dd>
            {value !== null && (
              <dd className="font-bold numeric">{formatAmount(value, currency)}</dd>
            )}
          </div>
        ))}
      </dl>
      {totals.missing_value !== null && totals.unvalued_count > 0 && (
        <p className="text-encre-2">{g.unvalued(totals.unvalued_count)}</p>
      )}
    </div>
  );
}

function GapRow({
  line,
  both,
  currency,
  onRecount,
}: {
  line: CountLine;
  both: boolean;
  currency: string;
  onRecount?: (line: CountLine) => void;
}) {
  const body = (
    <>
      <span className="flex min-w-0 flex-[1_1_180px] flex-col gap-0.5">
        <span className="text-libelle">{line.product_name}</span>
        <span className="text-muted-foreground tabular-nums">
          {line.counted_qty === null || line.zeroed
            ? `${line.zeroed ? g.zeroed : g.notCounted} · ${t.entry.expected(qtyWithUnit(line.expected_qty, line.unit))}`
            : g.line(
                qtyWithUnit(line.expected_qty, line.unit),
                qtyWithUnit(line.counted_qty, line.unit),
              )}
        </span>
        {line.remark && <span className="text-petit">{line.remark}</span>}
        {both && (
          <span>
            <PlaceTag place={line.place}>{t.place[line.place]}</PlaceTag>
          </span>
        )}
      </span>
      {line.gap !== null && (
        <span className="ml-auto flex shrink-0 flex-col items-end numeric">
          <span className={cn("text-[17px] font-extrabold", gapInk(line.gap))}>
            {gapText(line.gap, line.unit)}
          </span>
          {line.gap_value !== null && Number(line.gap_value) !== 0 && (
            <span className="text-petit font-bold">{formatAmount(line.gap_value, currency)}</span>
          )}
        </span>
      )}
    </>
  );
  const layout = "flex min-h-16 w-full flex-wrap items-center gap-x-4 gap-y-1 px-3 py-3 text-left";
  if (!onRecount) return <div className={layout}>{body}</div>;
  return (
    <button
      type="button"
      title={g.recount(line.product_name)}
      onClick={() => onRecount(line)}
      className={cn(
        layout,
        "rounded-mini outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50",
      )}
    >
      {body}
    </button>
  );
}
