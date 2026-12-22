"use client";

import {
  keepPreviousData,
  useInfiniteQuery,
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  CalendarX,
  Check,
  Gift,
  Hammer,
  House,
  Minus,
  Plus,
  Search,
  ShieldAlert,
  Sigma,
  Truck,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";

import { DraftBanner } from "@/components/draft-banner";
import { BackLink } from "@/components/back-link";
import { FieldError } from "@/components/field-error";
import { PlaceChip } from "@/components/inventory/place-tone";
import { ChoiceTiles } from "@/components/kit/choice-tile";
import { MoreButton } from "@/components/kit/filter-chips";
import { BarcodeScanButton } from "@/components/products/barcode-scanner";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { cleanScannedCode } from "@/lib/delivery-scan";
import { ProductSquare } from "@/components/kit/list-row";
import { cleanQuantity } from "@/components/kit/quantity-stepper";
import { fieldClasses } from "@/components/kit/rubrique";
import { Skeleton } from "@/components/ui/skeleton";
import { useDraft } from "@/hooks/use-draft";
import { Can } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { draftOneOf, draftString } from "@/lib/drafts";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal, parseDecimalInput, subtractDecimal } from "@/lib/decimal";
import { formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { placeIn, placeQty, type Place } from "@/lib/locations";
import { qtyWithUnit, quantityInputMode } from "@/lib/units";
import { cn } from "@/lib/utils";

type StockLine = Schemas["StockLine"];
type Reason = Schemas["StockReason"];
type Direction = "more" | "less";

/** Raisons de la maquette 10, dans son ordre (ADR 0067) ; la première est choisie d'office. */
/**
 * Brouillon d'une correction (ADR 0101). Les choix d'office (Moins, 1, Abîmé) ne font pas un
 * brouillon ; la clé d'idempotence voyage avec lui.
 */
const DRAFT = {
  formId: "stock-correction",
  version: 1,
  fields: ["pickedId", "direction", "qty", "reason", "place", "idem", "search"],
  meaningful: ["direction", "qty", "reason"],
  keys: ["idem"],
} as const;
const SAVE_KEY = ["stock-correction", "save"];
const ALL_REASONS: readonly Reason[] = [
  "damaged",
  "expired",
  "lost_or_stolen",
  "home_use",
  "count_error",
  "found",
  "supplier_gift",
];

const REASONS: Record<Direction, readonly { value: Reason; icon: LucideIcon }[]> = {
  less: [
    { value: "damaged", icon: Hammer },
    { value: "expired", icon: CalendarX },
    { value: "lost_or_stolen", icon: ShieldAlert },
    { value: "home_use", icon: House },
    { value: "count_error", icon: Sigma },
  ],
  more: [
    { value: "count_error", icon: Sigma },
    { value: "found", icon: Search },
    { value: "supplier_gift", icon: Gift },
  ],
};

const t = labels.stock.correction;
/** Articles par page de la liste (recherche du serveur). */
const PAGE = 50;

const STEP = cn(
  "flex size-[60px] shrink-0 items-center justify-center rounded-[18px] border-2 border-input bg-card text-[28px] font-bold text-foreground",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50",
);

function stockText(line: StockLine): string {
  if (line.status === "out") return t.out;
  const qty = qtyWithUnit(line.qty_on_hand, line.unit);
  return line.status === "low" ? t.left(qty) : qty;
}

/**
 * « Corriger le stock », maquette v2 (écran 10) : à gauche les articles (les plus bas
 * d'abord, ordre du serveur), à droite ce que le logiciel compte, Plus ou Moins dans la
 * boutique, combien, pourquoi en tuiles, puis « Valider la correction ». Rien au clavier :
 * le premier article, « Moins », 1 et « Abîmé ou cassé » sont choisis d'office. Le type du
 * mouvement se déduit de la raison, le coût est le CMP (ADR 0067).
 */
export function StockCorrection({
  productId,
  place: askedPlace,
}: {
  productId?: string;
  /** « Corriger le dépôt » depuis la page Dépôt : le lieu déjà choisi (point 7.3). */
  place?: Place;
}) {
  const queryClient = useQueryClient();
  const idempotency = useIdempotencyKey();
  const [pickedId, setPickedId] = useState<string | undefined>(productId);
  const [direction, setDirection] = useState<Direction>("less");
  const [qty, setQty] = useState("1");
  const [reason, setReason] = useState<Reason>("damaged");
  // Où se trouve la marchandise (ADR 0148) : seulement avec une Réserve, en Business.
  const places = useStockPlaces();
  const choosable = places.hasReserve && places.canUseReserve;
  const [placeChoice, setPlaceChoice] = useState<Place>(askedPlace ?? "store");
  const place: Place = choosable ? placeChoice : "store";
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  // Recherche du serveur (prompt 50, bloc S) : nom, référence ou code-barres, sans accent.
  const [search, setSearch] = useState("");
  const term = useDebouncedValue(search.trim());
  // Dernier article choisi : il reste à droite pendant qu'une autre recherche se charge.
  const [snapshot, setSnapshot] = useState<StockLine | null>(null);
  const qtyRef = useRef<HTMLInputElement>(null);
  const saving = useIsMutating({ mutationKey: SAVE_KEY }) > 0;
  const draft = useDraft(
    { ...DRAFT, objectId: productId, busy: saving },
    {
      pickedId: pickedId ?? "",
      direction: direction === "less" ? "" : direction,
      qty: qty === "1" ? "" : qty,
      reason: reason === "damaged" ? "" : reason,
      place: placeChoice === "store" ? "" : placeChoice,
      idem: idempotency.key,
      search,
    },
    (fields) => {
      const picked = draftString(fields.pickedId);
      if (picked) setPickedId(picked);
      setDirection(draftOneOf(fields.direction, ["more", "less"] as const) ?? "less");
      setQty(draftString(fields.qty) || "1");
      setReason(draftOneOf(fields.reason, ALL_REASONS) ?? "damaged");
      setPlaceChoice(draftOneOf(fields.place, ["store", "reserve"] as const) ?? "store");
      setSearch(draftString(fields.search) ?? "");
      idempotency.restore(fields.idem);
    },
  );

  // Rien de tapé : 5 raccourcis, jamais d'article choisi d'avance (prompt 51, bloc C).
  const shortcuts = useQuery({
    queryKey: queryKeys.stock.list({ correction: true, shortcuts: true }),
    enabled: !term,
    queryFn: () => unwrap(api.GET("/api/v1/inventory/stock/correction-shortcuts")),
  });
  const stock = useInfiniteQuery({
    queryKey: queryKeys.stock.list({ correction: true, search: term }),
    enabled: Boolean(term),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { search: term || undefined, page: pageParam, page_size: PAGE } },
        }),
      ),
    // La liste d'avant reste affichée pendant qu'une autre recherche se charge.
    placeholderData: keepPreviousData,
    initialPageParam: 1,
    getNextPageParam: (last, pages) =>
      pages.reduce((count, page) => count + page.items.length, 0) < last.total
        ? last.page + 1
        : undefined,
  });
  const listed = (
    term ? (stock.data?.pages.flatMap((page) => page.items) ?? []) : (shortcuts.data?.items ?? [])
  ).filter((item) => item.is_stock_tracked !== false);
  // L'article choisi (venu de sa fiche, du brouillon, ou d'une recherche d'avant) peut ne
  // pas être dans la liste affichée : on le lit à part.
  const wanted = pickedId ?? productId;
  const inList = listed.some((item) => item.product_id === wanted);
  const asked = useQuery({
    queryKey: queryKeys.stock.list({ correction: true, product_id: wanted }),
    enabled: Boolean(wanted) && !(term ? stock.isPending : shortcuts.isPending) && !inList,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { product_id: wanted ? [wanted] : [] } },
        }),
      ),
  });
  // Venu de la fiche (`?product=`) ou d'un brouillon : l'article choisi est montré en tête,
  // même s'il n'est pas parmi les raccourcis (ADR 0151).
  const chosenLine =
    asked.data?.items.find((item) => item.product_id === wanted) ??
    (snapshot?.product_id === wanted ? snapshot : undefined);
  const loading = (term ? stock.isPending : shortcuts.isPending) && !snapshot;
  // Aucun article d'office : celui de `?product=`, du brouillon ou du choix (ADR 0151).
  const line =
    listed.find((item) => item.product_id === wanted) ??
    asked.data?.items.find((item) => item.product_id === wanted) ??
    (snapshot?.product_id === wanted ? snapshot : undefined);
  const shortcutKind = shortcuts.data?.kind ?? "none";
  const lines =
    !term && chosenLine && !listed.some((item) => item.product_id === chosenLine.product_id)
      ? [chosenLine, ...listed]
      : listed;

  const pick = (item: StockLine, focus = false) => {
    setPickedId(item.product_id);
    setSnapshot(item);
    setQty("1");
    setDone(null);
    if (focus) {
      // Le curseur sur la quantité, prête à être tapée.
      window.setTimeout(() => {
        qtyRef.current?.focus();
        qtyRef.current?.select();
      }, 0);
    }
  };

  // Scan ou douchette (Entrée) : un code-barres connu choisit son article tout de suite
  // (recherche exacte du prompt 33) ; sinon la recherche part, et un seul article ⇒ choisi.
  const [noMatch, setNoMatch] = useState(false);
  const findNow = async (raw: string) => {
    const typed = raw.trim();
    setNoMatch(false);
    if (!typed) return;
    const code = cleanScannedCode(typed);
    if (/^\d{8,14}$/.test(code)) {
      const scanned = await api
        .GET("/api/v1/inventory/products/by-barcode/{code}", { params: { path: { code } } })
        .then((result) => result.data)
        .catch(() => undefined);
      if (scanned?.is_stock_tracked) {
        const found = await unwrap(
          api.GET("/api/v1/inventory/stock", {
            params: { query: { product_id: [scanned.product_id] } },
          }),
        );
        const [item] = found.items;
        if (item) {
          setSearch("");
          pick(item, true);
          return;
        }
      }
    }
    setSearch(typed);
    const found = await unwrap(
      api.GET("/api/v1/inventory/stock", {
        params: { query: { search: typed, page_size: 2 } },
      }),
    );
    const tracked = found.items.filter((item) => item.is_stock_tracked !== false);
    if (tracked.length === 1) pick(tracked[0]!, true);
    else if (tracked.length === 0) setNoMatch(true);
  };

  const parsed = parseDecimalInput(qty);
  const positive = parsed !== null && compareDecimal(parsed, "0") === 1;
  // Avec une Réserve, on corrige un lieu : le reste se compte dans ce lieu.
  const counted = line ? (choosable ? placeQty(line, place) : line.qty_on_hand) : "0";
  const after =
    line && parsed !== null
      ? subtractDecimal(counted, direction === "less" ? parsed : `-${parsed}`)
      : null;
  const tooMany = after !== null && compareDecimal(after, "0") === -1;
  const ready = Boolean(line) && positive && !tooMany;

  const save = useMutation({
    mutationKey: SAVE_KEY,
    meta: { toastError: false },
    mutationFn: (body: Schemas["MovementCreate"]) =>
      unwrap(api.POST("/api/v1/inventory/movements", { body, headers: idempotency.headers })),
    onSuccess: () => {
      draft.clear();
      idempotency.renew();
      for (const key of [queryKeys.stock.all, queryKeys.products.all, queryKeys.movements.all]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      if (line && after !== null) {
        setDone(
          t.doneLine(
            line.name,
            qtyWithUnit(after, line.unit),
            labels.stock.reasons[reason].toLocaleLowerCase("fr-FR"),
          ),
        );
      }
      setQty("1");
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  const pickDirection = (next: Direction) => {
    setDirection(next);
    setReason(REASONS[next][0]!.value);
    setDone(null);
  };
  const step = (delta: 1 | -1) => {
    const current = Number((parseDecimalInput(qty) ?? "0").split(".")[0]);
    setQty(String(Math.max(1, current + delta)));
    setDone(null);
  };

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/products", label: labels.kit.nav.stock }} tone="stock" />
      {draft.restored && (
        <DraftBanner
          onClear={() => {
            setPickedId(productId);
            setDirection("less");
            setQty("1");
            setReason("damaged");
            setPlaceChoice("store");
            draft.clear();
          }}
        />
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
        <div className="flex flex-wrap gap-2.5">
          <Can permission="products:create">
            <Link
              href="/products/new"
              className="inline-flex min-h-bouton items-center gap-2.5 rounded-bouton border-2 border-input bg-card px-5 text-[17px] font-bold text-foreground outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
            >
              <Plus className="size-[22px]" aria-hidden />
              {labels.stock.newProduct}
            </Link>
          </Can>
          <Link
            href="/inventory/receive"
            className="inline-flex min-h-bouton items-center gap-2.5 rounded-bouton bg-stock px-5 text-[17px] font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            <Truck className="size-[22px]" aria-hidden />
            {labels.stock.receive}
          </Link>
        </div>
      </div>

      <div className="flex flex-wrap items-start gap-5">
        <section className="min-w-0 flex-[2_1_320px] rounded-carte border border-border bg-card p-3">
          <p id="which" className="px-2.5 pt-2 pb-1 text-libelle">
            {t.whichProduct}
          </p>
          <div className="flex flex-wrap items-center gap-2 px-1 pb-2">
            <div className="relative min-w-0 flex-[1_1_200px]">
              <Search
                className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-muted-foreground"
                aria-hidden
              />
              <input
                type="search"
                aria-label={t.search}
                placeholder={t.searchPlaceholder}
                autoComplete="off"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value);
                  setNoMatch(false);
                }}
                // Douchette : elle tape le code puis Entrée.
                onKeyDown={(event) => {
                  if (event.key !== "Enter") return;
                  event.preventDefault();
                  void findNow(search);
                }}
                className={cn(fieldClasses("stock"), "min-h-[52px] w-full pr-4 pl-12 text-corps")}
              />
            </div>
            <BarcodeScanButton
              onScan={(code) => void findNow(code)}
              label={t.scan}
              variant="stock"
              restoreFocus={false}
              className="min-h-[52px]"
            />
          </div>
          {!term && !loading && (
            <p
              id="shortcuts"
              className="px-2.5 pt-1 pb-1 text-petit font-bold text-muted-foreground"
            >
              {shortcutKind === "urgent"
                ? t.shortcutsUrgent
                : shortcutKind === "recent"
                  ? t.shortcutsRecent
                  : t.shortcutsNone}
            </p>
          )}
          {loading ? (
            <Skeleton className="h-72 w-full" />
          ) : !term && lines.length === 0 ? null : lines.length === 0 || noMatch ? (
            <div role="status" className="flex flex-col items-start gap-3 px-2.5 py-6">
              <p className="text-libelle">{t.noMatch}</p>
              <Can permission="products:create">
                <Link
                  href="/products/new"
                  className="inline-flex min-h-cible items-center gap-2 font-bold text-stock-encre underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  <Plus className="size-5" aria-hidden />
                  {t.createArticle}
                </Link>
              </Can>
            </div>
          ) : (
            <div role="radiogroup" aria-labelledby={term ? "which" : "which shortcuts"}>
              {lines.map((item) => {
                const picked = item.product_id === line?.product_id;
                return (
                  <button
                    key={item.product_id}
                    type="button"
                    role="radio"
                    aria-checked={picked}
                    onClick={() => pick(item)}
                    className={cn(
                      "flex min-h-[72px] w-full items-center gap-3 rounded-[18px] border-2 px-3.5 py-2.5 text-left",
                      "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                      picked ? "border-stock bg-stock-teinte" : "border-transparent hover:bg-muted",
                    )}
                  >
                    <ProductSquare name={item.name} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-libelle">{item.name}</span>
                      <span
                        className={cn(
                          "block font-semibold",
                          item.status === "ok" ? "text-muted-foreground" : "text-stock-encre",
                        )}
                      >
                        {stockText(item)}
                      </span>
                    </span>
                  </button>
                );
              })}
              {term && stock.hasNextPage && (
                <div className="px-2.5 pt-2">
                  <MoreButton
                    pending={stock.isFetchingNextPage}
                    onClick={() => void stock.fetchNextPage()}
                  />
                </div>
              )}
            </div>
          )}
        </section>

        <section className="flex min-w-0 flex-[3_1_460px] flex-col gap-[22px] rounded-carte border border-border bg-card p-carte">
          {done && (
            <p
              role="status"
              className="flex items-center gap-3.5 rounded-[18px] bg-ventes-teinte px-[18px] py-4 text-lg font-bold text-ventes-encre"
            >
              <span
                aria-hidden
                className="flex size-11 shrink-0 items-center justify-center rounded-full bg-ventes text-primary-foreground"
              >
                <Check className="size-6" strokeWidth={2.6} />
              </span>
              {done}
            </p>
          )}
          {line ? (
            <>
              <div className="flex items-center gap-4">
                <ProductSquare name={line.name} size="tres-grand" />
                <div className="min-w-0 flex-1">
                  <p className="text-[22px] leading-tight font-extrabold">{line.name}</p>
                  <p className="text-[17px] text-muted-foreground">
                    {t.counts}{" "}
                    <span className="font-extrabold numeric text-foreground">
                      {qtyWithUnit(line.qty_on_hand, line.unit)}
                    </span>
                  </p>
                </div>
              </div>

              {choosable && (
                <div>
                  <p id="correction-place" className="mb-2.5 text-libelle">
                    {labels.depot.adjust.question}
                  </p>
                  <div
                    role="group"
                    aria-labelledby="correction-place"
                    className="flex flex-wrap gap-2"
                  >
                    {(["store", "reserve"] as const).map((value) => (
                      <PlaceChip
                        key={value}
                        place={value}
                        className="min-h-[52px] flex-[1_1_140px]"
                        selected={place === value}
                        onClick={() => {
                          setPlaceChoice(value);
                          setDone(null);
                        }}
                      >
                        {placeIn(value)}{" "}
                        <span className="numeric">{formatQty(placeQty(line, value))}</span>
                      </PlaceChip>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <p id="in-shop" className="mb-2.5 text-libelle">
                  {t.inShop}
                </p>
                <div role="radiogroup" aria-labelledby="in-shop" className="flex flex-wrap gap-3">
                  {(["more", "less"] as const).map((value) => {
                    const Icon = value === "more" ? Plus : Minus;
                    const picked = direction === value;
                    return (
                      <button
                        key={value}
                        type="button"
                        role="radio"
                        aria-checked={picked}
                        onClick={() => pickDirection(value)}
                        className={cn(
                          "flex min-h-20 flex-[1_1_200px] items-center justify-center gap-3 rounded-tuile border-2 text-[19px] font-extrabold",
                          "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                          !picked && "border-input bg-card text-encre-2 hover:bg-voile",
                          picked &&
                            value === "more" &&
                            "border-ventes bg-ventes-teinte text-ventes-encre",
                          picked &&
                            value === "less" &&
                            "border-stock bg-stock-teinte text-stock-encre",
                        )}
                      >
                        <Icon className="size-7" aria-hidden />
                        {value === "more" ? t.more : t.less}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <p className="mb-2.5 text-libelle">{t.howMany}</p>
                <div className="flex flex-wrap items-center gap-3.5">
                  <button
                    type="button"
                    className={STEP}
                    onClick={() => step(-1)}
                    aria-label={labels.kit.decrease(line.name)}
                  >
                    <span aria-hidden>−</span>
                  </button>
                  <input
                    ref={qtyRef}
                    inputMode={quantityInputMode(line.unit)}
                    autoComplete="off"
                    aria-label={`${labels.kit.quantity} : ${line.name}`}
                    value={qty}
                    onChange={(event) => {
                      setQty(cleanQuantity(event.target.value));
                      setDone(null);
                    }}
                    className={cn(
                      fieldClasses("stock"),
                      "h-[60px] w-[110px] rounded-[18px] text-center text-[30px] font-extrabold numeric",
                    )}
                  />
                  <button
                    type="button"
                    className={STEP}
                    onClick={() => step(1)}
                    aria-label={labels.kit.increase(line.name)}
                  >
                    <span aria-hidden>+</span>
                  </button>
                  {after !== null && !tooMany && (
                    <p
                      role="status"
                      className="ml-auto rounded-champ bg-voile px-4 py-3 text-[17px] font-bold"
                    >
                      {t.after}{" "}
                      <span
                        className={cn(
                          "text-[22px] numeric",
                          line.reorder_point && compareDecimal(after, line.reorder_point) !== 1
                            ? "text-stock-encre"
                            : "text-ventes-encre",
                        )}
                      >
                        {qtyWithUnit(after, line.unit)}
                      </span>
                    </p>
                  )}
                </div>
                {tooMany && <FieldError message={t.tooMany(qtyWithUnit(counted, line.unit))} />}
              </div>

              <div>
                <p className="mb-2.5 text-libelle">{t.why}</p>
                <ChoiceTiles
                  label={t.why}
                  value={reason}
                  onValueChange={(next) => {
                    setReason(next);
                    setDone(null);
                  }}
                  rubrique="stock"
                  className="grid-cols-[repeat(auto-fill,minmax(150px,1fr))]"
                  choices={REASONS[direction].map((choice) => ({
                    value: choice.value,
                    label: labels.stock.reasons[choice.value],
                    icon: choice.icon,
                  }))}
                />
              </div>

              <FieldError message={error} />
              <button
                type="button"
                disabled={!ready || save.isPending}
                onClick={() => {
                  if (!line || parsed === null) return;
                  setError(null);
                  save.mutate({
                    product_id: line.product_id,
                    reason_code: reason,
                    qty_delta: direction === "less" ? `-${parsed}` : parsed,
                    // Sans Réserve, le serveur range au Magasin : rien à envoyer.
                    ...(choosable
                      ? {
                          location_id:
                            (place === "reserve" ? places.reserve?.id : places.store?.id) ?? null,
                        }
                      : {}),
                  });
                }}
                className={cn(
                  "flex min-h-bouton-principal w-full items-center justify-center gap-2.5 rounded-bouton bg-stock text-[21px] font-bold text-primary-foreground",
                  "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50",
                  "disabled:cursor-not-allowed disabled:bg-stock/45",
                )}
              >
                <Check className="size-[26px]" aria-hidden />
                {t.submit}
              </button>
            </>
          ) : (
            !loading && <p className="text-lg text-muted-foreground">{t.pickFirst}</p>
          )}
        </section>
      </div>
    </div>
  );
}
