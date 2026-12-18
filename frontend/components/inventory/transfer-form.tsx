"use client";

import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeftRight, ArrowRight, Check, Search, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { BackLink } from "@/components/back-link";
import { DraftBanner } from "@/components/draft-banner";
import { FieldError } from "@/components/field-error";
import { PlaceTag } from "@/components/inventory/place-tone";
import { TransfersExport } from "@/components/inventory/transfers-export";
import { Chip } from "@/components/kit/chip";
import { ProductSquare } from "@/components/kit/list-row";
import { cleanQuantity } from "@/components/kit/quantity-stepper";
import { fieldClasses } from "@/components/kit/rubrique";
import { BarcodeScanButton } from "@/components/products/barcode-scanner";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { useDraft } from "@/hooks/use-draft";
import { useCompanyLocale } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal, parseDecimalInput } from "@/lib/decimal";
import { cleanScannedCode } from "@/lib/delivery-scan";
import { draftOneOf, draftString } from "@/lib/drafts";
import { formatDateTime, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { DEPOT_PATH, placeQty, transferPreview, type Place, placeIn } from "@/lib/locations";
import { qtyWithUnit, quantityInputMode } from "@/lib/units";
import { cn } from "@/lib/utils";

type StockLine = Schemas["StockLine"];
type Line = { product: StockLine; qty: string };
type Direction = "to_store" | "to_reserve";

const d = labels.depot;
const t = d.transfer;
const DIRECTIONS: readonly Direction[] = ["to_store", "to_reserve"];
const SAVE_KEY = ["transfer", "save"];

/** Brouillon (ADR 0101) : le sens, les articles et leurs quantités, la note, la clé. */
const DRAFT = {
  formId: "transfer",
  version: 1,
  fields: ["direction", "lines", "note", "idem"],
  meaningful: ["lines", "note"],
  keys: ["idem"],
} as const;

/** D'où l'on part et où l'on va, pour un sens. */
function ends(direction: Direction): { from: Place; to: Place } {
  return direction === "to_store"
    ? { from: "reserve", to: "store" }
    : { from: "store", to: "reserve" };
}

async function stockLines(ids: readonly string[]): Promise<StockLine[]> {
  if (ids.length === 0) return [];
  const page = await unwrap(
    api.GET("/api/v1/inventory/stock", {
      params: { query: { product_id: [...ids], page_size: 100 } },
    }),
  );
  return page.items.filter((item) => item.is_stock_tracked);
}

/**
 * « Transférer » (prompt 49, F2, ADR 0148) : de la Réserve au Magasin par défaut, ou
 * l'inverse ; plusieurs articles, par recherche, scan ou douchette ; pour chacun, ce qui
 * restera de chaque côté avant de valider. Une seule écriture, sous clé d'idempotence :
 * le serveur déplace tout ou rien. Une boutique repassée sur Pro ne fait que vider sa
 * Réserve vers le Magasin.
 */
export function TransferForm({
  productId,
  fromDepot = false,
}: {
  productId?: string;
  /** Ouvert depuis la page Dépôt : on y revient après le transfert (point 7.4). */
  fromDepot?: boolean;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { timeZone } = useCompanyLocale();
  const idempotency = useIdempotencyKey();
  const places = useStockPlaces();
  const canTransfer = usePermission("inventory:transfer");
  const isManager = usePermission("company:update");
  const [chosen, setChosen] = useState<Direction>("to_store");
  // Repassée sur Pro : la Réserve se vide seulement vers le Magasin.
  const direction: Direction = places.emptyOnly ? "to_store" : chosen;
  const { from, to } = ends(direction);
  const [lines, setLines] = useState<Line[]>([]);
  const [note, setNote] = useState("");
  const [search, setSearch] = useState("");
  const term = useDebouncedValue(search.trim());
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [pending, setPending] = useState<{ productId: string; qty: string }[] | null>(null);
  const [seeded, setSeeded] = useState(false);
  const saving = useIsMutating({ mutationKey: SAVE_KEY }) > 0;

  const draft = useDraft(
    { ...DRAFT, busy: saving },
    {
      direction: chosen === "to_store" ? "" : chosen,
      lines:
        pending ?? lines.map((line) => ({ productId: line.product.product_id, qty: line.qty })),
      note,
      idem: idempotency.key,
    },
    (fields) => {
      setChosen(draftOneOf(fields.direction, DIRECTIONS) ?? "to_store");
      setNote(draftString(fields.note) ?? "");
      idempotency.restore(fields.idem);
      if (Array.isArray(fields.lines)) {
        setSeeded(true);
        setPending(
          fields.lines.flatMap((line: unknown) => {
            const { productId: id, qty } = (line ?? {}) as Record<string, unknown>;
            return typeof id === "string" && typeof qty === "string"
              ? [{ productId: id, qty }]
              : [];
          }),
        );
      }
    },
  );

  // Reprise du brouillon : les articles sont relus au serveur (quantités de chaque lieu).
  const restored = useQuery({
    queryKey: queryKeys.stock.list({ transfer: "draft", ids: pending?.map((p) => p.productId) }),
    enabled: Boolean(pending && pending.length > 0),
    queryFn: () => stockLines(pending!.map((line) => line.productId)),
  });
  if (pending && (pending.length === 0 || restored.data)) {
    const known = new Map((restored.data ?? []).map((item) => [item.product_id, item]));
    setLines(
      pending.flatMap((line) => {
        const product = known.get(line.productId);
        return product ? [{ product, qty: line.qty }] : [];
      }),
    );
    setPending(null);
  }

  // Depuis l'alerte « À sortir de la réserve » : l'article arrive déjà sur la liste.
  const prefill = useQuery({
    queryKey: queryKeys.stock.list({ transfer: "prefill", product_id: productId }),
    enabled: Boolean(productId) && !seeded,
    queryFn: () => stockLines([productId!]),
  });
  const first = prefill.data?.[0];
  if (!seeded && first) {
    setSeeded(true);
    setLines([{ product: first, qty: "" }]);
  }

  const found = useQuery({
    queryKey: queryKeys.stock.list({ transfer: "search", term, from }),
    enabled: term.length >= 2,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { search: term, location: from, page_size: 8 } },
        }),
      ),
  });
  const history = useQuery({
    queryKey: queryKeys.stock.transfers({ page_size: 10 }),
    enabled: places.hasReserve,
    queryFn: () =>
      unwrap(api.GET("/api/v1/inventory/transfers", { params: { query: { page_size: 10 } } })),
  });

  const add = (product: StockLine) => {
    setNotice(null);
    setLines((current) =>
      current.some((line) => line.product.product_id === product.product_id)
        ? current
        : [...current, { product, qty: "" }],
    );
    setSearch("");
  };

  const scan = async (raw: string) => {
    const code = cleanScannedCode(raw);
    if (!code) return;
    setNotice(null);
    try {
      const scanned = await unwrap(
        api.GET("/api/v1/inventory/products/by-barcode/{code}", { params: { path: { code } } }),
      );
      const [line] = await stockLines([scanned.product_id]);
      if (!line) {
        setNotice(t.short(placeIn(from), "0"));
        return;
      }
      const existing = lines.find((item) => item.product.product_id === line.product_id);
      if (existing) {
        // Un second scan du même article : un de plus, comme la livraison (ADR 0106).
        const qty = (
          BigInt((parseDecimalInput(existing.qty) ?? "0").split(".")[0] ?? "0") + 1n
        ).toString();
        setLines((current) =>
          current.map((item) =>
            item.product.product_id === line.product_id ? { ...item, qty } : item,
          ),
        );
      } else {
        setLines((current) => [...current, { product: line, qty: "1" }]);
      }
    } catch (failure) {
      setNotice(errorMessage(failure));
    }
  };

  const valid = lines.every((line) => {
    const qty = parseDecimalInput(line.qty);
    if (qty === null || compareDecimal(qty, "0") !== 1) return false;
    return !transferPreview(placeQty(line.product, from), placeQty(line.product, to), qty).short;
  });
  const blocked = !places.hasReserve || !canTransfer || lines.length === 0 || !valid;

  const save = useMutation({
    mutationKey: SAVE_KEY,
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/inventory/transfers", {
          body: {
            from_location_id: (from === "store" ? places.store?.id : places.reserve?.id) ?? "",
            to_location_id: (to === "store" ? places.store?.id : places.reserve?.id) ?? "",
            lines: lines.map((line) => ({
              product_id: line.product.product_id,
              qty: parseDecimalInput(line.qty) ?? "0",
            })),
            note: note.trim() || null,
          },
          headers: idempotency.headers,
        }),
      ),
    onSuccess: () => {
      draft.clear();
      idempotency.renew();
      setLines([]);
      setNote("");
      setDone(true);
      for (const key of [queryKeys.stock.all, queryKeys.products.all, queryKeys.movements.all]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      if (fromDepot) router.push(`${DEPOT_PATH}?transfert=ok`);
    },
    onError: (failure) => {
      if (failure instanceof ApiError && failure.code === "insufficient_stock_at_location") {
        void queryClient.invalidateQueries({ queryKey: queryKeys.stock.all });
      }
      setError(errorMessage(failure));
    },
  });

  const placeName = (id: string) =>
    id === places.store?.id ? d.store : id === places.reserve?.id ? d.reserve : d.reserve;

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/products", label: labels.kit.nav.stock }} tone="stock" />
      <div>
        <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
        <p className="text-lg text-muted-foreground">{t.subtitle}</p>
      </div>

      {places.loading ? (
        <Skeleton className="h-64 w-full rounded-carte" />
      ) : !places.hasReserve ? (
        <section className="rounded-carte border border-border bg-card p-carte">
          <p className="font-bold">{t.noReserve}</p>
          {isManager && places.canUseReserve && (
            <Link
              href="/settings#reserve"
              className="mt-2 inline-block font-bold text-stock-encre underline"
            >
              {d.activateCard.link}
            </Link>
          )}
        </section>
      ) : (
        <div className="flex flex-wrap items-start gap-5">
          <section className="min-w-0 flex-[3_1_500px] rounded-carte border border-border bg-card p-carte">
            {draft.restored && (
              <div className="mb-3">
                <DraftBanner
                  onClear={() => {
                    setLines([]);
                    setPending(null);
                    setNote("");
                    setChosen("to_store");
                    draft.clear();
                  }}
                />
              </div>
            )}
            {done && (
              <p
                role="status"
                className="mb-3 flex items-center gap-2 rounded-champ bg-ventes-teinte px-4 py-3 font-bold text-ventes-encre"
              >
                <Check className="size-5" aria-hidden />
                {t.done}
              </p>
            )}
            <div className="flex flex-wrap items-center gap-3">
              <p className="flex flex-wrap items-center gap-2 text-libelle" aria-live="polite">
                <span className="sr-only">{t.direction(d[from], d[to])}</span>
                <span aria-hidden className="contents">
                  <PlaceTag place={from}>{d[from]}</PlaceTag>
                  <ArrowRight className="size-5 shrink-0" />
                  <PlaceTag place={to}>{d[to]}</PlaceTag>
                </span>
              </p>
              {!places.emptyOnly && (
                <button
                  type="button"
                  onClick={() => {
                    setChosen(direction === "to_store" ? "to_reserve" : "to_store");
                    setDone(false);
                  }}
                  className="inline-flex min-h-12 items-center gap-2 rounded-bouton border-2 border-input bg-card px-4 font-bold outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  <ArrowLeftRight className="size-5" aria-hidden />
                  {t.swap}
                </button>
              )}
            </div>
            {places.emptyOnly && <p className="mt-2 text-stock-encre">{t.emptyOnly}</p>}

            <div className="mt-4">
              {lines.length === 0 && (
                <p className="border-t border-filet py-3.5 text-muted-foreground">{t.empty}</p>
              )}
              {lines.map((line, index) => {
                const name = line.product.name;
                const qty = parseDecimalInput(line.qty);
                const fromBefore = placeQty(line.product, from);
                const toBefore = placeQty(line.product, to);
                const preview =
                  qty !== null && compareDecimal(qty, "0") === 1
                    ? transferPreview(fromBefore, toBefore, qty)
                    : null;
                return (
                  <div
                    key={line.product.product_id}
                    className="flex flex-wrap items-center gap-3 border-t border-filet py-3.5"
                  >
                    <ProductSquare name={name} photo={line.product.photo} />
                    <div className="min-w-0 flex-[1_1_200px]">
                      <p className="font-bold">{name}</p>
                      <p className="numeric text-muted-foreground">
                        {preview
                          ? t.preview(
                              d[from],
                              formatQty(fromBefore),
                              formatQty(preview.fromAfter),
                              d[to],
                              formatQty(toBefore),
                              formatQty(preview.toAfter),
                            )
                          : d.places(
                              formatQty(placeQty(line.product, "store")),
                              formatQty(placeQty(line.product, "reserve")),
                              formatQty(line.product.qty_on_hand),
                            )}
                      </p>
                      {preview?.short && (
                        <FieldError
                          message={t.short(
                            placeIn(from),
                            qtyWithUnit(fromBefore, line.product.unit),
                          )}
                        />
                      )}
                    </div>
                    <input
                      inputMode={quantityInputMode(line.product.unit)}
                      autoComplete="off"
                      aria-label={t.qtyLabel(name)}
                      value={line.qty}
                      onChange={(event) => {
                        const value = cleanQuantity(event.target.value);
                        setDone(false);
                        setLines((current) =>
                          current.map((item, i) => (i === index ? { ...item, qty: value } : item)),
                        );
                      }}
                      className={cn(
                        fieldClasses("stock"),
                        "min-h-[52px] w-[110px] rounded-touche px-3 text-[19px] font-bold numeric",
                      )}
                    />
                    <button
                      type="button"
                      aria-label={t.remove(name)}
                      onClick={() => setLines((current) => current.filter((_, i) => i !== index))}
                      className="flex size-12 items-center justify-center rounded-touche border-2 border-input bg-card text-depenses-encre outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
                    >
                      <X className="size-[22px]" aria-hidden />
                    </button>
                  </div>
                );
              })}
            </div>

            <p className="mt-3 font-bold">{t.addLabel}</p>
            <BarcodeScanButton
              onScan={(code) => void scan(code)}
              label={labels.stockScreens.delivery.scan}
              variant="stock"
              restoreFocus={false}
              className="mt-2 min-h-[56px] w-full text-lg sm:w-auto"
            />
            {notice && (
              <p
                role="status"
                className="mt-3 rounded-champ bg-stock-teinte px-4 py-3 font-bold text-stock-encre"
              >
                {notice}
              </p>
            )}
            <div className="relative mt-3">
              <Search
                className="pointer-events-none absolute top-[15px] left-4 size-5 text-muted-foreground"
                aria-hidden
              />
              <input
                type="search"
                aria-label={labels.stockScreens.delivery.search}
                placeholder={labels.stockScreens.delivery.search}
                autoComplete="off"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                // Douchette : elle tape le code puis Entrée, sans ouvrir la caméra.
                onKeyDown={(event) => {
                  if (event.key !== "Enter") return;
                  event.preventDefault();
                  const typed = search;
                  setSearch("");
                  void scan(typed);
                }}
                className={cn(fieldClasses("stock"), "min-h-[52px] pr-4 pl-12 text-corps")}
              />
            </div>
            {term.length >= 2 && (found.data?.items.length ?? 0) > 0 && (
              <div className="mt-2 flex flex-wrap gap-2">
                {found.data?.items
                  .filter(
                    (item) =>
                      item.is_stock_tracked &&
                      !lines.some((line) => line.product.product_id === item.product_id),
                  )
                  .map((item) => (
                    <Chip
                      key={item.product_id}
                      rubrique="stock"
                      className="min-h-[52px]"
                      onClick={() => add(item)}
                    >
                      {labels.stockScreens.delivery.addOne(item.name)}
                    </Chip>
                  ))}
              </div>
            )}
          </section>

          <section className="flex min-w-0 flex-[2_1_320px] flex-col gap-4 rounded-carte border border-border bg-card p-carte">
            <label htmlFor="transfer-note" className="text-libelle">
              {t.note}
            </label>
            <textarea
              id="transfer-note"
              maxLength={500}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              className={cn(fieldClasses("stock"), "min-h-24 px-3 py-2 text-corps")}
            />
            <FieldError message={error} />
            <button
              type="button"
              disabled={blocked || save.isPending}
              onClick={() => {
                setError(null);
                save.mutate();
              }}
              className={cn(
                "min-h-bouton-principal w-full rounded-bouton bg-stock text-xl font-bold text-primary-foreground",
                "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50",
                "disabled:cursor-not-allowed disabled:bg-stock/45",
              )}
            >
              {save.isPending ? t.submitting : t.submit}
            </button>
          </section>
        </div>
      )}

      {places.hasReserve && (
        <section
          aria-labelledby="transfer-history"
          className="rounded-carte border border-border bg-card p-carte"
        >
          <h2 id="transfer-history" className="text-libelle">
            {t.history}
          </h2>
          {history.isPending ? (
            <Skeleton className="mt-3 h-20 w-full" />
          ) : (history.data?.items.length ?? 0) === 0 ? (
            <p className="mt-2 text-muted-foreground">{t.historyEmpty}</p>
          ) : (
            <ul className="mt-2">
              {history.data?.items.map((item) => (
                <li key={item.id} className="border-t border-filet py-3 first:border-t-0">
                  <p className="font-bold">
                    {t.direction(placeName(item.from_location_id), placeName(item.to_location_id))}
                  </p>
                  <ul>
                    {item.lines.map((line) => (
                      <li key={line.product_id} className="break-words">
                        {line.product_name ?? t.unknownProduct}{" "}
                        <span className="numeric">
                          {qtyWithUnit(line.qty, line.unit ?? "piece")}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <p className="text-petit text-muted-foreground">
                    {t.historyLine(
                      item.created_by_name ?? null,
                      formatDateTime(item.created_at, timeZone),
                    )}
                  </p>
                </li>
              ))}
            </ul>
          )}
          {/* Exporter l'historique sur une période (prompt 49 F3, ADR 0149). */}
          <div className="mt-5 border-t border-filet pt-4">
            <TransfersExport />
          </div>
        </section>
      )}
    </div>
  );
}
