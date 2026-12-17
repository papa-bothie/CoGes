"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import {
  ArrowLeftRight,
  Loader2,
  Menu,
  Package,
  Plus,
  Search,
  SlidersVertical,
  Truck,
  X,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { ErrorState } from "@/components/error-state";
import { Chip } from "@/components/kit/chip";
import { ProductSquare } from "@/components/kit/list-row";
import { fieldClasses } from "@/components/kit/rubrique";
import { SecondaryLink } from "@/components/kit/secondary-action";
import {
  PLACE_PANEL_ID,
  PLACE_TONE,
  StockPlaceTabs,
  placeTabId,
  type PlaceTab,
} from "@/components/inventory/stock-place-tabs";
import { ProductHint } from "@/components/products/product-hint";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { useCompanyLocale } from "@/hooks/use-me";
import { Can, usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { useCategories } from "@/lib/api/queries/categories";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import {
  hideProCard,
  lastStockTab,
  placeIn,
  placeQty,
  proCardHidden,
  rememberStockTab,
  type Place,
} from "@/lib/locations";
import { productHints } from "@/lib/product-hint";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";
import { AccountantExports } from "@/components/pdf-export";

type StockLine = Schemas["StockLine"];

const t = labels.stockScreens.list;
const PAGE_SIZE = 50;

const STATUS_INK = {
  ok: "text-foreground",
  low: "text-stock-encre",
  out: "text-depenses-encre",
} as const;
const STATUS_BAR = { ok: "bg-ventes", low: "bg-barre-sortie", out: "bg-depenses" } as const;

/** Quantité affichée : « Épuisé », « Plus que 2 sacs », « 18 boîtes », rien si non suivi. */
function stockText(line: StockLine): string {
  if (!line.is_stock_tracked) return labels.products.notTracked;
  const qty = qtyWithUnit(line.qty_on_hand, line.unit);
  if (line.status === "out") return t.outText;
  return line.status === "low" ? t.left(qty) : qty;
}

/** Largeur de la barre : le niveau, au moins 6 % pour un article qui en a encore. */
function barPercent(line: StockLine): number {
  if (line.status === "out") return 0;
  return Math.max(6, Math.round(Number(line.level) * 100));
}

/** Dans la vue d'un lieu (amendement du 17 décembre, point 4) : la quantité du lieu. */
function placeText(line: StockLine, place: Place): string {
  const qty = line.place_qty ?? placeQty(line, place);
  return d.placeQty(placeIn(place), Number(qty) > 0 ? qtyWithUnit(qty, line.unit) : d.empty);
}

function placeBar(line: StockLine): number {
  if (line.place_status === "out") return 0;
  return Math.max(6, Math.round(Number(line.place_level ?? "0") * 100));
}

const SHORTCUT = cn(
  "flex min-h-20 items-center gap-3 rounded-carte border border-border bg-card px-5 text-libelle text-foreground",
  "outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50",
);

/**
 * L'écran Stock de la maquette v2 (07) : valeur du stock, raccourcis (livraison,
 * correction, rayons), recherche, puces d'état et de rayon, et la liste des articles,
 * épuisés d'abord, chacun avec sa quantité en couleur et sa barre de niveau. Filtre et
 * recherche restent dans l'URL ; le journal de tous les mouvements reste derrière un
 * lien (ADR 0071).
 */
/** Puces d'état : leur valeur est celle du paramètre `status` de `/inventory/stock`. */
const STATUS_FILTERS = ["watch", "low", "out"] as const;
const d = labels.depot;
const noSubscription = () => () => {};

export function ProductsListView() {
  const table = useTableParams();
  const { currency } = useCompanyLocale();
  const filter = table.get("filter") ?? "all";
  const [text, setText] = useState(table.search);
  const term = useDebouncedValue(text.trim());
  const { setSearch } = table;
  useEffect(() => {
    if (term !== table.search) setSearch(term);
  }, [term, table.search, setSearch]);

  const places = useStockPlaces();
  const canTransfer = usePermission("inventory:transfer");
  const isManager = usePermission("company:update");
  // L'onglet « En boutique » ou « Au dépôt » : seulement avec un dépôt (ADR 0148). Il est
  // dans l'adresse de la page, et retenu dans le navigateur pour la visite suivante.
  const placeParam = table.get("place");
  const place: Place | undefined = places.hasReserve
    ? placeParam === "store" || placeParam === "reserve"
      ? placeParam
      : undefined
    : undefined;
  const tab: PlaceTab = place ?? "all";
  const { setFilter } = table;
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current || places.loading) return;
    restored.current = true;
    if (!places.hasReserve || placeParam !== null) return;
    const stored = lastStockTab();
    if (stored === "store" || stored === "reserve") setFilter("place", stored);
  }, [places.loading, places.hasReserve, placeParam, setFilter]);
  const chooseTab = (next: PlaceTab) => {
    rememberStockTab(next);
    // Les puces d'état se lisent sur le lieu : on repart de « Tous ».
    table.update({ place: next === "all" ? null : next, filter: null, page: null });
  };
  // Boutique Pro : la carte « Vous avez un dépôt ? », masquable 30 jours (point 5).
  // Lue dans le navigateur seulement (rien côté serveur) ; « Masquer » la retire aussitôt.
  const proCardShown = useSyncExternalStore(
    noSubscription,
    () => !proCardHidden(),
    () => false,
  );
  const [dismissed, setDismissed] = useState(false);
  const proCard = proCardShown && !dismissed;

  const categories = useCategories();
  const summary = useQuery({
    queryKey: [...queryKeys.stock.all, "summary"],
    queryFn: () => unwrap(api.GET("/api/v1/inventory/stock/summary")),
  });
  // Le résumé du lieu : ses articles, sa quantité et sa valeur (point 4).
  const placeSummary = useQuery({
    queryKey: [...queryKeys.stock.all, "summary", place],
    enabled: place !== undefined,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock/summary", { params: { query: { location: place } } }),
      ),
  });
  // Au dépôt, pas de seuil : les puces d'état n'y ont pas de sens.
  const statusFilters = place === "reserve" ? [] : STATUS_FILTERS;
  const byStatus = statusFilters.find((value) => value === filter);
  const filters = {
    status: byStatus,
    category_id: filter !== "all" && !byStatus ? filter : undefined,
    search: table.search || undefined,
    location: place,
  };
  const stock = useInfiniteQuery({
    queryKey: queryKeys.stock.list({ infinite: true, ...filters }),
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
  const hints = productHints(lines.map((line) => ({ ...line, id: line.product_id })));
  const counts = summary.data;
  const chipCounts = place ? placeSummary.data : counts;
  const placeCount = (kind: Place) =>
    (kind === "store" ? places.store : places.reserve)?.product_count ?? 0;
  // La valeur totale du stock : au gérant et à qui voit les bénéfices (ADR 0137) ; le vendeur
  // n'a que le nombre d'articles.
  const [countText, prefix, value, suffix] = counts
    ? counts.stock_value
      ? t.summary(t.count(counts.product_count), formatAmount(counts.stock_value, currency))
      : [t.count(counts.product_count)]
    : [];

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
          <p className="text-lg text-muted-foreground">
            {counts ? (
              <>
                {countText}
                {value && (
                  <>
                    {" "}
                    {prefix}{" "}
                    <span className="font-extrabold numeric text-stock-encre">{value}</span>{" "}
                    {suffix}
                  </>
                )}
              </>
            ) : (
              " "
            )}
          </p>
          {/* Stock entré sans prix d'achat : la valeur ne le compte pas (ADR 0138). */}
          {counts?.stock_value && counts.incomplete_count > 0 && (
            <p className="text-petit text-stock-encre">
              <span className="font-bold">{labels.purchaseCost.valueIncomplete}</span>
              {" · "}
              {labels.purchaseCost.valueIncompleteHint(counts.incomplete_count)}
            </p>
          )}
        </div>
        <Can permission="products:create">
          <Link
            href="/products/new"
            className={cn(
              "inline-flex min-h-[60px] items-center gap-2.5 rounded-bouton bg-stock px-[22px] text-[19px] font-bold text-primary-foreground",
              "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50",
            )}
          >
            <Plus className="size-6" aria-hidden />
            {t.newArticle}
          </Link>
        </Can>
      </div>

      {places.emptyOnly && places.leftInReserve > 0 && (
        <section
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-carte border border-stock-anneau bg-stock-teinte px-5 py-4"
        >
          <p className="font-semibold text-stock-encre">{d.downgraded(places.leftInReserve)}</p>
          {canTransfer && (
            <SecondaryLink href="/inventory/transfer">{d.downgradedAction}</SecondaryLink>
          )}
        </section>
      )}

      {isManager && !places.loading && !places.hasReserve && places.canUseReserve && (
        <section className="flex flex-wrap items-center gap-4 rounded-carte border border-border bg-card px-5 py-4">
          <Package className="size-[30px] shrink-0 text-stock" aria-hidden />
          <div className="min-w-0 flex-[1_1_220px]">
            <h2 className="text-libelle">{d.activateCard.title}</h2>
            <p className="text-muted-foreground">{d.activateCard.text}</p>
          </div>
          <SecondaryLink href="/settings#reserve">{d.activateCard.link}</SecondaryLink>
        </section>
      )}

      {isManager && proCard && !places.loading && !places.hasReserve && !places.canUseReserve && (
        <section
          aria-labelledby="depot-pro-title"
          className="flex flex-wrap items-center gap-3 rounded-carte border border-border bg-card px-4 py-3"
        >
          <Package className="size-6 shrink-0 text-stock" aria-hidden />
          <p className="min-w-0 flex-[1_1_200px]">
            <span id="depot-pro-title" className="font-bold">
              {d.proCard.title}
            </span>{" "}
            <span className="text-muted-foreground">{d.proCard.text}</span>
          </p>
          <Link
            href="/settings/subscription"
            className="inline-flex min-h-11 items-center font-bold text-stock-encre underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {d.proCard.link}
          </Link>
          <button
            type="button"
            aria-label={d.proCard.dismiss}
            onClick={() => {
              hideProCard();
              setDismissed(true);
            }}
            className="inline-flex size-11 items-center justify-center rounded-full text-muted-foreground outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            <X className="size-5" aria-hidden />
          </button>
        </section>
      )}

      {places.hasReserve && (
        <StockPlaceTabs
          value={tab}
          onChange={chooseTab}
          counts={{ store: placeCount("store"), reserve: placeCount("reserve") }}
          alerts={{
            all: (counts?.low_count ?? 0) + (counts?.out_count ?? 0),
            store: counts?.to_move_count ?? 0,
          }}
        />
      )}

      <div
        {...(places.hasReserve
          ? {
              role: "tabpanel",
              id: PLACE_PANEL_ID,
              "aria-labelledby": placeTabId(tab),
            }
          : {})}
        className="flex flex-col gap-5"
      >
        {place && (
          <PlaceBand
            place={place}
            summary={placeSummary.data}
            currency={currency}
            canTransfer={canTransfer}
          />
        )}

        <Can permission="inventory:create">
          <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3">
            <Link href="/inventory/receive" className={SHORTCUT}>
              <Truck className="size-[30px] text-stock" aria-hidden />
              {t.receive}
            </Link>
            <Link href="/inventory/adjust" className={SHORTCUT}>
              <SlidersVertical className="size-[30px] text-stock" aria-hidden />
              {t.adjust}
            </Link>
            <Link href="/products/categories" className={SHORTCUT}>
              <Menu className="size-[30px] text-stock" aria-hidden />
              {t.shelves}
            </Link>
            {places.hasReserve && canTransfer && (
              <Link href="/inventory/transfer" className={SHORTCUT}>
                <ArrowLeftRight className="size-[30px] text-stock" aria-hidden />
                {d.transferShortcut}
              </Link>
            )}
          </div>
        </Can>

        <div className="relative">
          <Search
            className="pointer-events-none absolute top-[17px] left-4 size-[22px] text-muted-foreground"
            aria-hidden
          />
          <label htmlFor="stock-search" className="sr-only">
            {t.searchLabel}
          </label>
          <input
            id="stock-search"
            type="search"
            autoComplete="off"
            placeholder={t.search}
            value={text}
            onChange={(event) => setText(event.target.value)}
            className={cn(fieldClasses("stock"), "min-h-14 pr-4 pl-12 text-libelle font-normal")}
          />
        </div>

        <div role="group" aria-label={t.filters} className="flex flex-wrap gap-2">
          {[
            { value: "all", label: t.all },
            // La carte « À surveiller » de l'accueil ouvre ce filtre (ADR 0110).
            ...(place === "reserve"
              ? []
              : [
                  {
                    value: "watch",
                    label: t.watch((chipCounts?.low_count ?? 0) + (chipCounts?.out_count ?? 0)),
                  },
                  { value: "low", label: t.low(chipCounts?.low_count ?? 0) },
                  { value: "out", label: t.out(chipCounts?.out_count ?? 0) },
                ]),
            ...(categories.data ?? [])
              .filter((category) => category.parent_id === null)
              .map((category) => ({ value: category.id, label: category.name })),
          ].map((chip) => (
            <Chip
              key={chip.value}
              rubrique="stock"
              tone="plein"
              className="font-semibold"
              selected={filter === chip.value}
              onClick={() => table.setFilter("filter", chip.value === "all" ? null : chip.value)}
            >
              {chip.label}
            </Chip>
          ))}
        </div>

        {stock.isError ? (
          <ErrorState error={stock.error} onRetry={() => void stock.refetch()} />
        ) : stock.isPending ? (
          <Skeleton className="h-96 w-full rounded-carte" />
        ) : lines.length === 0 ? (
          <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
            <p className="font-bold">
              {place && !table.search && filter === "all" ? d.band.empty(placeIn(place)) : t.empty}
            </p>
            <p className="mt-1 text-muted-foreground">{t.emptyHint}</p>
          </section>
        ) : (
          <section className="rounded-carte border border-border bg-card p-2.5">
            {lines.map((line) => (
              <div key={line.product_id} className="flex flex-col">
                <Link
                  href={`/products/${line.product_id}`}
                  className={cn(
                    "flex min-h-24 flex-wrap items-center gap-x-4 gap-y-3 rounded-[18px] px-3.5 py-3 text-foreground",
                    "outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50",
                  )}
                >
                  <ProductSquare name={line.name} size="moyen" photo={line.photo} />
                  <span className="min-w-0 flex-[1_1_220px]">
                    <span className="block text-libelle">{line.name}</span>
                    <ProductHint text={hints.get(line.product_id)} name={line.name} />
                    <span className="block text-muted-foreground">
                      {t.sold(line.category_name, formatAmount(line.unit_price, currency))}
                    </span>
                  </span>
                  {place && line.is_stock_tracked ? (
                    <span className="flex min-w-[150px] flex-col items-end gap-1.5">
                      <span
                        className={cn(
                          "text-[17px] font-extrabold",
                          place === "store" && line.place_status
                            ? STATUS_INK[line.place_status]
                            : "text-foreground",
                        )}
                      >
                        {placeText(line, place)}
                      </span>
                      <span className="text-petit numeric text-muted-foreground">
                        {d.total(qtyWithUnit(line.qty_on_hand, line.unit))}
                      </span>
                      {place === "store" && line.place_status && (
                        <span
                          role="img"
                          aria-label={t.level(line.name, placeBar(line))}
                          className="h-2.5 w-[140px] overflow-hidden rounded-full bg-filet"
                        >
                          <span
                            className={cn(
                              "block h-full rounded-full",
                              STATUS_BAR[line.place_status],
                            )}
                            style={{ width: `${placeBar(line)}%` }}
                          />
                        </span>
                      )}
                    </span>
                  ) : (
                    <span className="flex min-w-[150px] flex-col items-end gap-1.5">
                      <span className={cn("text-[17px] font-extrabold", STATUS_INK[line.status])}>
                        {stockText(line)}
                      </span>
                      {places.hasReserve && line.is_stock_tracked && <PlacePills line={line} />}
                      {line.is_stock_tracked && (
                        <span
                          role="img"
                          aria-label={t.level(line.name, barPercent(line))}
                          className="h-2.5 w-[140px] overflow-hidden rounded-full bg-filet"
                        >
                          <span
                            className={cn("block h-full rounded-full", STATUS_BAR[line.status])}
                            style={{ width: `${barPercent(line)}%` }}
                          />
                        </span>
                      )}
                    </span>
                  )}
                </Link>
                {/* « Sortir du dépôt » : hors du lien de la ligne (jamais un lien dans un lien). */}
                {place === "store" && line.to_move && canTransfer && (
                  <Link
                    href={`/inventory/transfer?product=${line.product_id}`}
                    aria-label={d.moveOutLabel(line.name)}
                    className={cn(
                      "mr-3.5 mb-2 inline-flex min-h-11 items-center gap-2 self-end rounded-full border-2 px-4 font-bold",
                      PLACE_TONE.reserve.ring,
                      PLACE_TONE.reserve.ink,
                      "outline-none hover:bg-stock-teinte focus-visible:ring-3 focus-visible:ring-ring/50",
                    )}
                  >
                    <ArrowLeftRight className="size-4" aria-hidden />
                    {d.moveOut}
                  </Link>
                )}
              </div>
            ))}
          </section>
        )}
      </div>
      <div ref={sentinel} aria-hidden className="h-px" />
      {isFetchingNextPage && (
        <p className="flex items-center justify-center gap-2 text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {labels.table.loading}
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        <Can permission="inventory:read">
          <SecondaryLink href="/inventory">{t.journal}</SecondaryLink>
        </Can>
        <Can permission={{ allOf: ["costs:read", "inventory:read"] }}>
          <SecondaryLink href="/inventory/a-completer">
            {labels.purchaseCost.stockLink}
          </SecondaryLink>
        </Can>
      </div>
      <AccountantExports kinds={["stock"]} rubrique="stock" />
    </div>
  );
}

/** « En boutique 8 · Au dépôt 30 · Total 38 », chaque lieu dans sa pastille colorée. */
function PlacePills({ line }: { line: StockLine }) {
  return (
    <span className="flex flex-wrap items-center justify-end gap-1.5 text-petit numeric">
      {(["store", "reserve"] as const).map((kind) => {
        const tone = PLACE_TONE[kind];
        const Icon = tone.icon;
        return (
          <span
            key={kind}
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-semibold",
              tone.tint,
              tone.ink,
              tone.ring,
            )}
          >
            <Icon className="size-3.5" aria-hidden />
            {d.pill(placeIn(kind), formatQty(placeQty(line, kind)))}
          </span>
        );
      })}
      <span className="text-muted-foreground">{d.total(formatQty(line.qty_on_hand))}</span>
    </span>
  );
}

/**
 * L'en-tête de la vue d'un lieu (point 4) : son nom et son icône sur sa couleur, ses
 * articles, sa quantité et sa valeur (au gérant seul, ADR 0137) ; au dépôt, « Transférer
 * vers la boutique » en évidence.
 */
function PlaceBand({
  place,
  summary,
  currency,
  canTransfer,
}: {
  place: Place;
  summary: Schemas["StockSummary"] | undefined;
  currency: string;
  canTransfer: boolean;
}) {
  const tone = PLACE_TONE[place];
  const Icon = tone.icon;
  const name = placeIn(place);
  return (
    <section
      aria-labelledby="place-band-title"
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-3 rounded-carte border-2 px-5 py-4",
        tone.tint,
        tone.ring,
      )}
    >
      <Icon className={cn("size-9 shrink-0", tone.ink)} aria-hidden />
      <div className="min-w-0 flex-[1_1_200px]">
        <h2 id="place-band-title" className={cn("text-titre-carte", tone.ink)}>
          {name}
        </h2>
        <p className="numeric text-foreground">
          {summary
            ? d.band.summary(summary.product_count, formatQty(summary.place_qty ?? "0"))
            : " "}
        </p>
        {summary?.stock_value && (
          <p className="font-bold numeric text-foreground">
            {d.band.value(name, formatAmount(summary.stock_value, currency))}
          </p>
        )}
      </div>
      {place === "reserve" && canTransfer && (
        <Link
          href="/inventory/transfer"
          className="inline-flex min-h-[54px] items-center gap-2 rounded-champ bg-stock px-5 font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          <ArrowLeftRight className="size-5" aria-hidden />
          {d.band.toStore}
        </Link>
      )}
    </section>
  );
}
