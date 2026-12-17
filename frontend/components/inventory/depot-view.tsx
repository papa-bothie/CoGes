"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowLeftRight, Check, Loader2, Package, Search } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { ErrorState } from "@/components/error-state";
import { PLACE_TONE } from "@/components/inventory/place-tone";
import { TransfersExport } from "@/components/inventory/transfers-export";
import { Chip } from "@/components/kit/chip";
import { ProductSquare } from "@/components/kit/list-row";
import { fieldClasses } from "@/components/kit/rubrique";
import { SecondaryLink } from "@/components/kit/secondary-action";
import { StockExports } from "@/components/pdf-export";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { useCompanyLocale } from "@/hooks/use-me";
import { Can, usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { TRANSFER_EXPORTS } from "@/lib/access";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { DEPOT_PATH, placeQty } from "@/lib/locations";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

type StockLine = Schemas["StockLine"];

const d = labels.depot;
const p = d.page;
const PAGE_SIZE = 50;
const SORTS = ["qty", "status"] as const;
type Sort = (typeof SORTS)[number];

/** Les écrans ouverts depuis le dépôt y reviennent (`?from=`, ADR 0082). */
const FROM = `from=${encodeURIComponent(DEPOT_PATH)}`;

/**
 * La page Dépôt (prompt 49, point 7.3 ; ADR 0148) : en-tête ambre, « Transférer vers la
 * boutique » en évidence, la réception et la correction déjà réglées « Au dépôt », et la
 * liste des seuls articles que le dépôt contient, par quantité ou par nom. Une boutique
 * repassée sur Pro garde la page pour vider son dépôt.
 */
export function DepotView() {
  const table = useTableParams();
  const { currency } = useCompanyLocale();
  const places = useStockPlaces();
  const canTransfer = usePermission("inventory:transfer");
  const sort: Sort = table.get("sort") === "status" ? "status" : "qty";
  const transferred = table.get("transfert") === "ok";
  const [text, setText] = useState(table.search);
  const term = useDebouncedValue(text.trim());
  const { setSearch } = table;
  useEffect(() => {
    if (term !== table.search) setSearch(term);
  }, [term, table.search, setSearch]);

  const summary = useQuery({
    queryKey: [...queryKeys.stock.all, "summary", "reserve"],
    enabled: places.hasReserve,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock/summary", { params: { query: { location: "reserve" } } }),
      ),
  });
  const filters = {
    location: "reserve" as const,
    sort,
    search: table.search || undefined,
  };
  const stock = useInfiniteQuery({
    queryKey: queryKeys.stock.list({ infinite: true, ...filters }),
    enabled: places.hasReserve,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { ...filters, page: pageParam, page_size: PAGE_SIZE } },
        }),
      ),
    initialPageParam: 1,
    getNextPageParam: (last, pages) =>
      pages.reduce((count, page) => count + page.items.length, 0) < last.total
        ? last.page + 1
        : undefined,
  });

  const sentinel = useRef<HTMLDivElement>(null);
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = stock;
  useEffect(() => {
    const target = sentinel.current;
    if (!target || !hasNextPage || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting) && !isFetchingNextPage) {
          void fetchNextPage();
        }
      },
      { rootMargin: "256px" },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);

  const lines = stock.data?.pages.flatMap((page) => page.items) ?? [];
  const info = summary.data;
  const empty = !table.search && lines.length === 0;
  // Repassée sur Pro : on ne range plus au dépôt, on le vide seulement (règle F1).
  const canFill = !places.emptyOnly;

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <header className="-mx-4 -mt-4 flex flex-col gap-2 bg-depot px-5 pt-3 pb-5 text-sur-depot sm:mx-0 sm:mt-0 sm:rounded-carte">
        <Link
          href="/products"
          className="inline-flex min-h-11 items-center gap-2 self-start font-bold underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          <ArrowLeft className="size-[22px]" aria-hidden />
          {labels.kit.nav.stock}
        </Link>
        <div className="flex items-center gap-3">
          <Package className="size-10 shrink-0" strokeWidth={1.75} aria-hidden />
          <h1 className="text-titre-page leading-[1.3] tracking-[-0.01em]">{p.title}</h1>
        </div>
        <p className="flex flex-wrap gap-x-1.5 text-lg">
          <span className="numeric">
            {info ? d.summary(info.product_count, formatQty(info.place_qty ?? "0")) : " "}
          </span>
          {info?.stock_value && info.product_count > 0 && (
            <span className="font-bold numeric">
              {"· "}
              {d.value(formatAmount(info.stock_value, currency))}
            </span>
          )}
        </p>
      </header>

      {places.emptyOnly && places.leftInReserve > 0 && (
        <section
          role="status"
          className="rounded-carte border border-depot-anneau bg-depot-teinte px-5 py-4 font-semibold text-depot-encre"
        >
          {d.downgraded(places.leftInReserve)}
        </section>
      )}

      {transferred && (
        <p
          role="status"
          className="flex items-center gap-2 rounded-champ bg-ventes-teinte px-4 py-3 font-bold text-ventes-encre"
        >
          <Check className="size-5" aria-hidden />
          {p.done}
        </p>
      )}

      {!places.loading && !places.hasReserve ? (
        <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
          <p className="font-bold">{p.noReserve}</p>
        </section>
      ) : (
        <>
          {!empty && (
            <div className="flex flex-wrap items-center gap-3">
              {canTransfer && (
                <Link
                  href={`/inventory/transfer?${FROM}`}
                  className={cn(
                    "inline-flex min-h-[60px] items-center gap-2.5 rounded-bouton bg-stock px-[22px] text-[19px] font-bold text-primary-foreground",
                    "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50",
                  )}
                >
                  <ArrowLeftRight className="size-6" aria-hidden />
                  {p.toStore}
                </Link>
              )}
              {canFill && (
                // Côte à côte, sur une ligne et du même style (point 7.6).
                <div className="flex w-full gap-3">
                  <Can permission={{ allOf: ["inventory:create", "debts:create"] }}>
                    <SecondaryLink
                      href={`/inventory/receive?place=reserve&${FROM}`}
                      className="min-w-0 flex-1 px-2 text-[15px] whitespace-nowrap"
                    >
                      {p.receive}
                    </SecondaryLink>
                  </Can>
                  <Can permission="inventory:create">
                    <SecondaryLink
                      href={`/inventory/adjust?place=reserve&${FROM}`}
                      className="min-w-0 flex-1 px-2 text-[15px] whitespace-nowrap"
                    >
                      {p.adjust}
                    </SecondaryLink>
                  </Can>
                </div>
              )}
            </div>
          )}

          {stock.isError ? (
            <ErrorState error={stock.error} onRetry={() => void stock.refetch()} />
          ) : stock.isPending || places.loading ? (
            <Skeleton className="h-96 w-full rounded-carte" />
          ) : empty ? (
            <section className="flex flex-col items-center gap-4 rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
              <Package className={cn("size-12", PLACE_TONE.reserve.ink)} aria-hidden />
              <p className="font-bold">{p.empty}</p>
              {canFill && (
                <Can permission={{ allOf: ["inventory:create", "debts:create"] }}>
                  <SecondaryLink href={`/inventory/receive?place=reserve&${FROM}`}>
                    {p.receive}
                  </SecondaryLink>
                </Can>
              )}
            </section>
          ) : (
            <>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-[17px] left-4 size-[22px] text-muted-foreground"
                  aria-hidden
                />
                <label htmlFor="depot-search" className="sr-only">
                  {p.searchLabel}
                </label>
                <input
                  id="depot-search"
                  type="search"
                  autoComplete="off"
                  placeholder={p.search}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  className={cn(
                    fieldClasses("stock"),
                    "min-h-14 pr-4 pl-12 text-libelle font-normal",
                  )}
                />
              </div>
              <div role="group" aria-label={p.sort} className="flex flex-wrap gap-2">
                {SORTS.map((value) => (
                  <Chip
                    key={value}
                    rubrique="stock"
                    tone="plein"
                    className="font-semibold"
                    selected={sort === value}
                    onClick={() => table.setFilter("sort", value === "qty" ? null : value)}
                  >
                    {value === "qty" ? p.sortQty : p.sortName}
                  </Chip>
                ))}
              </div>
              {lines.length === 0 ? (
                <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
                  <p className="font-bold">{p.noMatch}</p>
                </section>
              ) : (
                <section
                  aria-label={p.list}
                  className="rounded-carte border border-border bg-card p-2.5"
                >
                  <ul className="flex flex-col">
                    {lines.map((line) => (
                      <li key={line.product_id}>
                        <DepotRow line={line} />
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </>
          )}
          <div ref={sentinel} aria-hidden className="h-px" />
          {isFetchingNextPage && (
            <p className="flex items-center justify-center gap-2 text-muted-foreground">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              {labels.table.loading}
            </p>
          )}
          <DepotExports />
        </>
      )}
    </div>
  );
}

/**
 * « Pour votre comptable » de la page Dépôt (prompt 49 F3, ADR 0149) : le dépôt seul à ce
 * jour, en PDF ou en Excel, et l'historique des transferts sur une période. Rien sans les
 * droits (lire le stock et exporter).
 */
function DepotExports() {
  const allowed = usePermission(TRANSFER_EXPORTS);
  if (!allowed) return null;
  return (
    <section
      aria-label={labels.pdfExport.section}
      className="flex flex-col gap-5 border-t border-filet pt-4"
    >
      <h2 className="text-titre-carte">{labels.pdfExport.section}</h2>
      <StockExports place="reserve" title={labels.pdfExport.depotStock} />
      <TransfersExport />
    </section>
  );
}

/** « Au dépôt : 30 sacs » en grand, « En boutique : 8 » en petit et en vert ; la fiche au toucher. */
function DepotRow({ line }: { line: StockLine }) {
  const atReserve = line.place_qty ?? placeQty(line, "reserve");
  const atStore = placeQty(line, "store");
  return (
    <Link
      href={`/products/${line.product_id}?${FROM}`}
      className={cn(
        "flex min-h-24 items-center gap-4 rounded-[18px] px-3.5 py-3 text-foreground",
        "outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50",
      )}
    >
      <ProductSquare name={line.name} size="moyen" photo={line.photo} />
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="text-libelle">{line.name}</span>
        <span className={cn("text-[17px] font-extrabold", PLACE_TONE.reserve.ink)}>
          {d.placeQty(d.inReserve, qtyWithUnit(atReserve, line.unit))}
        </span>
        <span className={cn("text-petit font-bold numeric", PLACE_TONE.store.ink)}>
          {d.placeQty(d.inStore, formatQty(atStore))}
        </span>
      </span>
    </Link>
  );
}
