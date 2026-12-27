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
import { CategoryFilter } from "@/components/kit/category-filter";
import { Chip } from "@/components/kit/chip";
import { ChipRow } from "@/components/kit/chip-row";
import { ProductSquare } from "@/components/kit/list-row";
import { fieldClasses } from "@/components/kit/rubrique";
import { SecondaryLink } from "@/components/kit/secondary-action";
import { PLACE_TONE, StoreTag } from "@/components/inventory/place-tone";
import { ProductHint } from "@/components/products/product-hint";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { Can, usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { useSearchText } from "@/hooks/use-search-text";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { useCategories } from "@/lib/api/queries/categories";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { DEPOT_PATH, hideProCard, placeQty, proCardHidden } from "@/lib/locations";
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

/** Avec un dépôt, le chiffre principal est la boutique (point 7) : « En boutique : 8 sacs ». */
function storeText(line: StockLine): string {
  const qty = line.place_qty ?? placeQty(line, "store");
  return d.placeQty(d.inStore, Number(qty) > 0 ? qtyWithUnit(qty, line.unit) : d.empty);
}

function storeBar(line: StockLine): number {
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
  const [text, setText] = useSearchText(table);

  const places = useStockPlaces();
  const canTransfer = usePermission("inventory:transfer");
  const isManager = usePermission("company:update");
  // Avec un dépôt, l'écran Stock est la boutique (prompt 49, point 7) : tous les articles,
  // la quantité en boutique en grand, état et puces lus sur la boutique.
  const atStore = places.hasReserve;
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
  // Le résumé de la boutique (puces) et celui du dépôt (sa carte).
  const storeSummary = useQuery({
    queryKey: [...queryKeys.stock.all, "summary", "store"],
    enabled: atStore,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock/summary", { params: { query: { location: "store" } } }),
      ),
  });
  const reserveSummary = useQuery({
    queryKey: [...queryKeys.stock.all, "summary", "reserve"],
    enabled: atStore,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock/summary", { params: { query: { location: "reserve" } } }),
      ),
  });
  const byStatus = STATUS_FILTERS.find((value) => value === filter);
  // `?category=` porte la catégorie ; l'ancien `?filter=<catégorie>` (favoris, liens
  // d'avant le bloc F) se lit encore comme une catégorie.
  const legacyCategory = !table.get("category") && filter !== "all" && !byStatus ? filter : null;
  const categoryId = table.get("category") ?? legacyCategory;
  const status = byStatus ?? "all";
  const filters = {
    status: byStatus,
    category_id: categoryId ?? undefined,
    search: table.search || undefined,
    location: atStore ? ("store" as const) : undefined,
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
  // Avec un dépôt, les trois valeurs d'une même réponse (gérant seul, ADR 0155).
  const byPlace =
    atStore && counts?.stock_value && counts.store_value && counts.reserve_value
      ? ([
          { key: "store", label: d.inStore, value: counts.store_value },
          { key: "reserve", label: d.inReserve, value: counts.reserve_value },
          { key: "total", label: d.values.total, value: counts.stock_value },
        ] as const)
      : null;
  const chipCounts = atStore ? storeSummary.data : counts;
  // La valeur totale du stock : au gérant et à qui voit les bénéfices (ADR 0137) ; le vendeur
  // n'a que le nombre d'articles.
  const [countText, prefix, value, suffix] = counts
    ? counts.stock_value
      ? t.summary(t.count(counts.product_count), formatAmount(counts.stock_value, currency))
      : [t.count(counts.product_count)]
    : [];

  // « À sortir du dépôt » en tête, sous son titre (le serveur les met d'abord).
  const grouped = atStore && lines.some((line) => line.to_move);
  const moving = grouped ? lines.filter((line) => line.to_move) : [];
  const resting = grouped ? lines.filter((line) => !line.to_move) : lines;
  // Le nombre total tant que rien ne restreint la liste ; sinon ce qui est listé.
  const toMoveTotal =
    !table.search && status === "all" && !categoryId
      ? (counts?.to_move_count ?? moving.length)
      : moving.length;

  const renderRow = (line: StockLine) => (
    <div className="flex flex-col">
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
        {atStore && line.is_stock_tracked ? (
          <span className="flex min-w-[150px] flex-col items-end gap-1.5">
            <span
              className={cn(
                "text-[17px] font-extrabold",
                line.place_status ? STATUS_INK[line.place_status] : "text-foreground",
              )}
            >
              {storeText(line)}
            </span>
            {Number(placeQty(line, "reserve")) > 0 && (
              <span className={cn("text-petit font-bold numeric", PLACE_TONE.reserve.ink)}>
                {d.plusReserve(formatQty(placeQty(line, "reserve")))}
              </span>
            )}
            {line.place_status && (
              <span
                role="img"
                aria-label={t.level(line.name, storeBar(line))}
                className="h-2.5 w-[140px] overflow-hidden rounded-full bg-filet"
              >
                <span
                  className={cn("block h-full rounded-full", STATUS_BAR[line.place_status])}
                  style={{ width: `${storeBar(line)}%` }}
                />
              </span>
            )}
          </span>
        ) : (
          <span className="flex min-w-[150px] flex-col items-end gap-1.5">
            <span className={cn("text-[17px] font-extrabold", STATUS_INK[line.status])}>
              {stockText(line)}
            </span>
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
      {atStore && line.to_move && canTransfer && (
        <Link
          href={`/inventory/transfer?product=${line.product_id}`}
          aria-label={d.moveOutLabel(line.name)}
          className={cn(
            "mr-3.5 mb-2 inline-flex min-h-11 items-center gap-2 self-end rounded-full border-2 px-4 font-bold",
            PLACE_TONE.reserve.ring,
            PLACE_TONE.reserve.ink,
            "outline-none hover:bg-depot-teinte focus-visible:ring-3 focus-visible:ring-ring/50",
          )}
        >
          <ArrowLeftRight className="size-4" aria-hidden />
          {d.moveOut}
        </Link>
      )}
    </div>
  );

  const shortcuts = [
    { href: "/inventory/receive", icon: Truck, label: t.receive },
    { href: "/inventory/adjust", icon: SlidersVertical, label: t.adjust },
    { href: "/products/categories", icon: Menu, label: t.shelves },
    ...(places.hasReserve && canTransfer
      ? [{ href: "/inventory/transfer", icon: ArrowLeftRight, label: d.transferShortcut }]
      : []),
  ];

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
            {atStore && <StoreTag />}
          </div>
          <p className="text-lg text-muted-foreground">
            {counts && atStore ? (
              // Avec un dépôt, la ligne dit que c'est le total des deux lieux.
              <>
                {d.totalLine(counts.product_count)}
                {counts.stock_value && !byPlace && (
                  <>
                    {" · "}
                    <span className="font-extrabold numeric text-stock-encre">
                      {formatAmount(counts.stock_value, currency)}
                    </span>
                  </>
                )}
              </>
            ) : counts ? (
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
          {byPlace && (
            <div className="flex flex-col gap-x-3 text-lg text-muted-foreground sm:flex-row sm:flex-wrap">
              <p id="stock-values">{d.values.title}</p>
              <dl
                aria-labelledby="stock-values"
                className="flex flex-col gap-x-4 sm:flex-row sm:flex-wrap"
              >
                {byPlace.map(({ key, label, value: amount }) => (
                  <div key={key} className="flex gap-x-1.5">
                    <dt>{label}</dt>
                    <dd
                      className={cn(
                        "font-extrabold numeric",
                        key === "total" ? "text-stock-encre" : PLACE_TONE[key].ink,
                      )}
                    >
                      {formatAmount(amount, currency)}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
          {/* Stock entré sans prix d'achat : la valeur ne le compte pas (ADR 0138). */}
          {counts?.stock_value && counts.incomplete_count > 0 && (
            <p className="text-petit text-stock-encre">
              <span className="font-bold">{labels.purchaseCost.valueIncomplete}</span>
              {" · "}
              {byPlace
                ? d.noCost(
                    counts.incomplete_count,
                    counts.store_incomplete_count ?? 0,
                    counts.reserve_incomplete_count ?? 0,
                  )
                : labels.purchaseCost.valueIncompleteHint(counts.incomplete_count)}
            </p>
          )}
        </div>
        {/* « Nouvel article » et, à sa droite, la petite carte Dépôt (point 7.6). */}
        <div className="flex flex-wrap items-stretch gap-3">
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
          {atStore && (
            <DepotCard
              info={reserveSummary.data}
              currency={currency}
              toMove={counts?.to_move_count ?? 0}
            />
          )}
        </div>
      </div>

      {places.emptyOnly && places.leftInReserve > 0 && (
        <section
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-carte border border-depot-anneau bg-depot-teinte px-5 py-4"
        >
          <p className="font-semibold text-depot-encre">{d.downgraded(places.leftInReserve)}</p>
          {canTransfer && (
            <SecondaryLink href="/inventory/transfer">{d.downgradedAction}</SecondaryLink>
          )}
        </section>
      )}

      {isManager && !places.loading && !places.hasReserve && places.canUseReserve && (
        <section className="flex flex-wrap items-center gap-4 rounded-carte border border-border bg-card px-5 py-4">
          <Package className="size-[30px] shrink-0 text-depot-encre" aria-hidden />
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
          <Package className="size-6 shrink-0 text-depot-encre" aria-hidden />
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

      <Can permission="inventory:create">
        <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3">
          {shortcuts.map(({ href, icon: Icon, label }) => (
            <Link key={href} href={href} className={SHORTCUT}>
              <Icon className="size-[30px] text-stock" aria-hidden />
              {label}
            </Link>
          ))}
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

      <div className="flex flex-col gap-2">
        <ChipRow label={t.filters} selected={status}>
          {[
            { value: "all", label: t.all },
            // La carte « À surveiller » de l'accueil ouvre ce filtre (ADR 0110).
            {
              value: "watch",
              label: t.watch((chipCounts?.low_count ?? 0) + (chipCounts?.out_count ?? 0)),
            },
            { value: "low", label: t.low(chipCounts?.low_count ?? 0) },
            { value: "out", label: t.out(chipCounts?.out_count ?? 0) },
          ].map((chip) => (
            <Chip
              key={chip.value}
              rubrique="stock"
              tone="plein"
              className="font-semibold"
              selected={status === chip.value}
              onClick={() =>
                table.update({
                  filter: chip.value === "all" ? null : chip.value,
                  // Un ancien `?filter=<catégorie>` passe dans `category` ; sinon on n'y
                  // touche pas (un autre changement peut être en route).
                  ...(legacyCategory ? { category: legacyCategory } : {}),
                  page: null,
                })
              }
            >
              {chip.label}
            </Chip>
          ))}
        </ChipRow>
        {(categories.data?.length ?? 0) > 0 && (
          <CategoryFilter
            categories={categories.data ?? []}
            value={categoryId}
            onChange={(next) =>
              table.update({
                category: next,
                ...(legacyCategory ? { filter: null } : {}),
                page: null,
              })
            }
          />
        )}
      </div>

      {stock.isError ? (
        <ErrorState error={stock.error} onRetry={() => void stock.refetch()} />
      ) : stock.isPending ? (
        <Skeleton className="h-96 w-full rounded-carte" />
      ) : lines.length === 0 ? (
        <section className="rounded-carte border border-border bg-card px-5 py-10 text-center text-lg">
          <p className="font-bold">{t.empty}</p>
          <p className="mt-1 text-muted-foreground">{t.emptyHint}</p>
        </section>
      ) : (
        <section className="rounded-carte border border-border bg-card p-2.5">
          {grouped ? (
            <>
              <h2
                id="to-move-title"
                className={cn("px-3.5 pt-1 font-extrabold", PLACE_TONE.reserve.ink)}
              >
                {d.toMoveGroup(toMoveTotal)}
              </h2>
              <ul aria-labelledby="to-move-title" className="flex flex-col">
                {moving.map((line) => (
                  <li key={line.product_id}>{renderRow(line)}</li>
                ))}
              </ul>
              {resting.length > 0 && <hr className="mx-3.5 my-2 border-filet" />}
              {resting.map((line) => (
                <div key={line.product_id}>{renderRow(line)}</div>
              ))}
            </>
          ) : (
            lines.map((line) => <div key={line.product_id}>{renderRow(line)}</div>)
          )}
        </section>
      )}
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

/**
 * La carte Dépôt (prompt 49, points 7.2 et 7.6 ; prompt 53, ADR 0155) : un lieu, pas un
 * raccourci. À côté de « Nouvel article », dessous sur téléphone, fond ambre (la seule carte
 * colorée de l'écran) ; « 3 articles · 16 unités · Valeur 9 600 F » en petit (la valeur au
 * gérant seul), et en pastille les articles à sortir.
 */
function DepotCard({
  info,
  currency,
  toMove,
}: {
  info: Schemas["StockSummary"] | undefined;
  currency: string;
  toMove: number;
}) {
  const count = info?.product_count ?? 0;
  const qty = formatQty(info?.place_qty ?? "0");
  const value = info?.stock_value && count > 0 ? formatAmount(info.stock_value, currency) : null;
  return (
    <Link
      href={DEPOT_PATH}
      aria-label={d.card.name(count, qty, value, toMove)}
      className={cn(
        "relative inline-flex min-h-[60px] items-center gap-2 rounded-bouton bg-depot py-1.5 pr-3.5 pl-3 text-sur-depot",
        "outline-none hover:bg-depot/90 focus-visible:ring-3 focus-visible:ring-ring/50",
      )}
    >
      <Package className="size-6 shrink-0" strokeWidth={2} aria-hidden />
      <span className="flex flex-col leading-tight">
        <span className="text-[17px] font-extrabold">{d.card.title}</span>
        <span className="flex flex-wrap gap-x-1 text-petit">
          <span className="numeric">{info ? d.summary(count, qty) : " "}</span>
          {value && <span className="font-bold numeric">· {d.value(value)}</span>}
        </span>
      </span>
      {toMove > 0 && (
        // Comme la pastille des alertes : le nombre à sortir, dit en entier dans le nom.
        <span
          aria-hidden
          className="absolute -top-2 -right-2 grid h-6 min-w-6 place-items-center rounded-full bg-stock px-1 text-mini leading-none font-extrabold numeric text-primary-foreground ring-2 ring-background"
        >
          {toMove}
        </span>
      )}
    </Link>
  );
}
