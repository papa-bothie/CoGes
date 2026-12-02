"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { ErrorState } from "@/components/error-state";
import { LockedFeatureCard } from "@/components/locked-feature";
import { Chip } from "@/components/kit/chip";
import { fieldClasses } from "@/components/kit/rubrique";
import { QuoteStatusPill } from "@/components/sales/quote-status";
import { SalesTabs } from "@/components/sales/sales-tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { Can } from "@/hooks/use-permission";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { hasFeature } from "@/lib/offres";
import { displayNumber } from "@/lib/units";
import { cn } from "@/lib/utils";

type Quote = Schemas["QuoteRead"];
type Status = Quote["status"];

const t = labels.quotes;

/** Les puces de statut : des groupes simples, jamais les sept statuts à la fois. */
export const QUOTE_FILTERS = {
  all: [],
  open: ["draft", "sent", "negotiating"],
  accepted: ["accepted"],
  converted: ["converted"],
  closed: ["refused", "expired"],
} as const satisfies Record<string, readonly Status[]>;
type Filter = keyof typeof QUOTE_FILTERS;

function isFilter(value: string | null): value is Filter {
  return value !== null && value in QUOTE_FILTERS;
}

/**
 * Liste des devis (ADR 0136) : les plus récents d'abord, filtres par statut, recherche par
 * client ou numéro, « Expire dans N jours » sur les devis encore ouverts. Sur Pro, la carte
 * « Disponible avec Business » remplace la liste : jamais un 403 brut.
 */
export function QuotesListView() {
  const { data: me } = useMe();
  const allowed = me === undefined ? undefined : hasFeature(me.plan?.features, "quotes");

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <SalesTabs current="quotes" />
      {allowed === false ? (
        <>
          <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
          <LockedFeatureCard
            title={t.locked.title}
            description={t.locked.description}
            className="border border-border bg-card"
          />
        </>
      ) : allowed ? (
        <QuoteList />
      ) : (
        <Skeleton className="h-96 w-full rounded-carte" />
      )}
    </div>
  );
}

function QuoteList() {
  const table = useTableParams();
  const { currency } = useCompanyLocale();
  const filterParam = table.get("status");
  const filter: Filter = isFilter(filterParam) ? filterParam : "all";
  const [text, setText] = useState(table.search);
  const term = useDebouncedValue(text.trim());
  const { setSearch } = table;
  useEffect(() => {
    if (term !== table.search) setSearch(term);
  }, [term, table.search, setSearch]);

  const query = {
    status: [...QUOTE_FILTERS[filter]] as Status[],
    search: table.search || undefined,
    page_size: 100,
  };
  const quotes = useQuery({
    queryKey: queryKeys.quotes.list(query),
    queryFn: () => unwrap(api.GET("/api/v1/quotes", { params: { query } })),
  });

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
        <Can permission="quotes:create">
          <Link
            href="/sales/quotes/new"
            className={cn(
              "inline-flex min-h-[60px] items-center gap-2.5 rounded-bouton bg-ventes px-[22px] text-[19px] font-bold text-primary-foreground",
              "outline-none hover:bg-ventes/90 focus-visible:ring-3 focus-visible:ring-ring/50",
            )}
          >
            <Plus className="size-6" aria-hidden />
            {t.newQuote}
          </Link>
        </Can>
      </div>

      <div className="relative">
        <Search
          className="pointer-events-none absolute top-[17px] left-4 size-[22px] text-muted-foreground"
          aria-hidden
        />
        <label htmlFor="quote-search" className="sr-only">
          {t.searchLabel}
        </label>
        <input
          id="quote-search"
          type="search"
          autoComplete="off"
          placeholder={t.search}
          value={text}
          onChange={(event) => setText(event.target.value)}
          className={cn(fieldClasses("ventes"), "min-h-14 pr-4 pl-12 text-libelle font-normal")}
        />
      </div>

      <div role="group" aria-label={t.filters.label} className="flex flex-wrap gap-2">
        {(Object.keys(QUOTE_FILTERS) as Filter[]).map((value) => (
          <Chip
            key={value}
            tone="plein"
            className="font-semibold"
            selected={filter === value}
            onClick={() => table.setFilter("status", value === "all" ? null : value)}
          >
            {t.filters[value]}
          </Chip>
        ))}
      </div>

      {quotes.isError ? (
        <ErrorState error={quotes.error} onRetry={() => void quotes.refetch()} />
      ) : quotes.isPending ? (
        <Skeleton className="h-96 w-full rounded-carte" />
      ) : quotes.data.items.length === 0 ? (
        <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
          <p className="font-bold">{t.empty}</p>
          <p className="mt-1 text-muted-foreground">{t.emptyHint}</p>
        </section>
      ) : (
        <section className="rounded-carte border border-border bg-card p-3 text-card-foreground">
          {quotes.data.items.map((quote) => (
            <QuoteRow key={quote.id} quote={quote} currency={currency} />
          ))}
        </section>
      )}
    </>
  );
}

function QuoteRow({ quote, currency }: { quote: Quote; currency: string }) {
  const soon = quote.expires_in_days !== null && quote.expires_in_days <= 7;
  return (
    <Link
      href={`/sales/quotes/${quote.id}`}
      className="flex min-h-[72px] items-center gap-3 rounded-mini border-t border-filet px-2 py-3 first:border-t-0 hover:bg-muted"
    >
      <div className="min-w-0 flex-1">
        <p className="truncate text-lg font-bold">{quote.customer_name ?? "—"}</p>
        <p className="text-muted-foreground">
          {t.line(displayNumber(quote.quote_no), quote.line_count)}
        </p>
        {quote.expires_in_days !== null && (
          <p
            className={cn("text-sm font-bold", soon ? "text-stock-encre" : "text-muted-foreground")}
          >
            {t.expiresIn(quote.expires_in_days)}
          </p>
        )}
      </div>
      <div className="flex flex-col items-end gap-1.5">
        <span className="text-lg font-extrabold numeric">
          {formatAmount(quote.total, currency)}
        </span>
        <QuoteStatusPill status={quote.status} />
      </div>
      <ChevronRight className="size-5 shrink-0 text-muted-foreground" aria-hidden />
    </Link>
  );
}
