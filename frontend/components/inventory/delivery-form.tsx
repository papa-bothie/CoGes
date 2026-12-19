"use client";

import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Search, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { NewProductForm, type Intake } from "@/app/(app)/products/new/new-product-form";
import { PaymentMethodIcon } from "@/components/kit/payment-method-icon";
import { BackLink } from "@/components/back-link";
import { DraftBanner } from "@/components/draft-banner";
import { FieldError } from "@/components/field-error";
import { PlaceChip } from "@/components/inventory/place-tone";
import { cleanAmount } from "@/components/kit/amount-field";
import { Chip } from "@/components/kit/chip";
import { LONG_LIST, SearchList } from "@/components/kit/search-list";
import { ProductSquare } from "@/components/kit/list-row";
import { cleanQuantity } from "@/components/kit/quantity-stepper";
import { fieldClasses } from "@/components/kit/rubrique";
import { PersonFormDialog } from "@/components/people/person-form-dialog";
import { BarcodeScanButton } from "@/components/products/barcode-scanner";
import { ProductHint } from "@/components/products/product-hint";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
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
import {
  addScannedLine,
  cleanScannedCode,
  stockEffects,
  type DeliveryLine,
  type LineProduct,
} from "@/lib/delivery-scan";
import { draftOneOf, draftString } from "@/lib/drafts";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { insertAt, showUndo } from "@/lib/undo-toast";
import { lastDeliveryPlace, placeIn, rememberDeliveryPlace, type Place } from "@/lib/locations";
import { typedAmount, wholeUnits } from "@/lib/payment-amount";
import { addDays, todayIn } from "@/lib/period";
import { productHints } from "@/lib/product-hint";
import { qtyWithUnit, quantityInputMode } from "@/lib/units";
import { cn } from "@/lib/utils";

type StockLine = Schemas["StockLine"];
type Mode = "now" | "part" | "later";
type Method = "cash" | "wave" | "orange_money";
type Line = DeliveryLine;

const t = labels.stockScreens.delivery;
const MODES: readonly Mode[] = ["now", "part", "later"];
const METHODS: readonly Method[] = ["cash", "wave", "orange_money"];
const DUE_DAYS = [7, 15, 30] as const;
const PLACES: readonly Place[] = ["store", "reserve"];

/**
 * Brouillon d'une livraison (ADR 0101) : des lignes réduites à l'article, la quantité et le
 * prix ; l'article est relu au serveur à la reprise. La clé d'idempotence voyage avec lui.
 */
const DRAFT = {
  formId: "delivery",
  version: 1,
  fields: ["supplierId", "lines", "mode", "paid", "method", "dueDays", "place", "idem"],
  meaningful: ["lines", "paid"],
  keys: ["idem"],
} as const;
const SAVE_KEY = ["delivery", "save"];
type DraftLine = { productId: string; qty: string; cost: string };

/**
 * Prix d'achat proposé, en francs entiers : le dernier coût d'achat s'il est connu (scan), sinon
 * le prix d'achat moyen ; vide s'il n'y en a pas. Sans `costs:read`, le serveur n'envoie ni l'un
 * ni l'autre (ADR 0137) : le champ reste vide, à taper depuis la facture du fournisseur.
 */
function suggestedCost(line: {
  avg_cost: string | null;
  last_purchase_cost?: string | null;
}): string {
  const known = line.last_purchase_cost ?? line.avg_cost;
  if (!known) return "";
  const cost = wholeUnits(known);
  return cost > 0n ? cost.toString() : "";
}

/** Ce qu'une ligne garde de l'article, quelle que soit la lecture qui l'a donné. */
function lineProduct(item: LineProduct): LineProduct {
  const { product_id, name, description, sku, unit, qty_on_hand } = item;
  return { product_id, name, description, sku, unit, qty_on_hand };
}

type Notice = { tone: "info" | "attention"; text: string };

/** Ce qui distingue chaque article d'une liste (ADR 0108), indexé par `product_id`. */
function hintsOf(items: readonly LineProduct[] | undefined) {
  return productHints((items ?? []).map((item) => ({ ...item, id: item.product_id })));
}

/** Nom d'un article proposé, et ce qui le distingue sur une seconde ligne tronquée. */
function ChoiceName({ name, hint }: { name: string; hint: string | undefined }) {
  if (!hint) return <>{name}</>;
  return (
    <span className="flex max-w-[220px] min-w-0 flex-col items-start">
      <span>{name}</span>
      <ProductHint text={hint} name={name} />
    </span>
  );
}

/** Total d'une ligne, en francs entiers (quantité décimale, prix entier). */
function lineTotal(line: Line): bigint {
  const qty = parseDecimalInput(line.qty);
  if (!qty || !line.cost) return 0n;
  const [whole = "0", fraction = ""] = qty.split(".");
  const scaled = BigInt(`${whole}${fraction.padEnd(3, "0").slice(0, 3)}`);
  return (scaled * typedAmount(line.cost) + 500n) / 1000n;
}

/**
 * « Recevoir une livraison », maquette v2 (écran 11) : qui livre, ce qui arrive (quantité et
 * prix d'achat tapés librement), le total, et comment on paie — tout maintenant, une
 * partie, ou plus tard avec une échéance. Une seule écriture, sous clé d'idempotence : le
 * stock, la dette fournisseur et le paiement partent ensemble (ADR 0071).
 */
export function DeliveryForm({
  productId,
  supplierId: askedSupplierId,
  place: askedPlace,
  qty: askedQty,
}: {
  productId?: string;
  /** « Recevoir une livraison » depuis une fiche fournisseur (écran 16) : déjà choisi. */
  supplierId?: string;
  /** « Recevoir au dépôt » depuis la page Dépôt : le lieu déjà choisi (point 7.3). */
  place?: Place;
  /** « Ajouter du stock » depuis « Nouvel article » : la quantité déjà saisie (ADR 0149). */
  qty?: string;
}) {
  const queryClient = useQueryClient();
  const { currency, timeZone } = useCompanyLocale();
  const idempotency = useIdempotencyKey();
  const [supplierId, setSupplierId] = useState<string | null>(askedSupplierId ?? null);
  // Fournisseur choisi par la recherche, au-delà des 100 premiers (ADR 0150).
  const [pickedSupplier, setPickedSupplier] = useState<{ id: string; name: string } | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [seeded, setSeeded] = useState(false);
  const [mode, setMode] = useState<Mode>("later");
  const [paid, setPaid] = useState("");
  const [method, setMethod] = useState<Method>("cash");
  const [dueDays, setDueDays] = useState<(typeof DUE_DAYS)[number]>(15);
  // Où ranger la livraison (ADR 0148) : le dernier choix est proposé.
  const places = useStockPlaces();
  const [placeChoice, setPlaceChoice] = useState<Place | null>(askedPlace ?? null);
  const choosable = places.hasReserve && places.canUseReserve;
  const storeIn: Place = choosable ? (placeChoice ?? lastDeliveryPlace() ?? "store") : "store";
  const [creating, setCreating] = useState(false);
  // Le fournisseur créé ici reste choisi même s'il n'est pas parmi les 100 premiers.
  const [created, setCreated] = useState<{ id: string; name: string } | null>(null);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [storedPlace, setStoredPlace] = useState<Place | null>(null);
  const term = useDebouncedValue(search.trim());
  const [pendingLines, setPendingLines] = useState<DraftLine[] | null>(null);
  const saving = useIsMutating({ mutationKey: SAVE_KEY }) > 0;
  const draft = useDraft(
    { ...DRAFT, busy: saving },
    {
      supplierId: supplierId ?? "",
      // Tant que les articles du brouillon sont relus, ce sont eux qu'on garde.
      lines:
        pendingLines ??
        lines.map((line) => ({
          productId: line.product.product_id,
          qty: line.qty,
          cost: line.cost,
        })),
      mode,
      paid,
      method,
      dueDays: String(dueDays),
      place: placeChoice ?? "",
      idem: idempotency.key,
    },
    (fields) => {
      const savedSupplier = draftString(fields.supplierId);
      if (savedSupplier) setSupplierId(savedSupplier);
      setMode(draftOneOf(fields.mode, MODES) ?? "later");
      setPaid(draftString(fields.paid) ?? "");
      setMethod(draftOneOf(fields.method, METHODS) ?? "cash");
      const days = Number(draftString(fields.dueDays));
      setDueDays(DUE_DAYS.find((value) => value === days) ?? 15);
      setPlaceChoice(draftOneOf(fields.place, PLACES) ?? null);
      idempotency.restore(fields.idem);
      if (Array.isArray(fields.lines)) {
        setSeeded(true);
        setPendingLines(
          fields.lines.flatMap((line: unknown) => {
            const { productId, qty, cost } = (line ?? {}) as Record<string, unknown>;
            return typeof productId === "string" &&
              typeof qty === "string" &&
              typeof cost === "string"
              ? [{ productId, qty, cost }]
              : [];
          }),
        );
      }
    },
  );
  // Reprise : les articles sont relus au serveur ; un article disparu est retiré, et dit.
  const restoredStock = useQuery({
    queryKey: queryKeys.stock.list({
      delivery: "draft",
      product_id: pendingLines?.map((line) => line.productId),
    }),
    enabled: Boolean(pendingLines && pendingLines.length > 0),
    queryFn: async (): Promise<LineProduct[]> => {
      const ids = pendingLines!.map((line) => line.productId);
      const stock = await unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { product_id: ids, page_size: 100 } },
        }),
      );
      const items: LineProduct[] = (stock?.items ?? []).map(lineProduct);
      // Un article encore jamais entré (créé ici par un scan, ADR 0106) n'a pas de ligne de
      // stock : sa fiche suffit, à zéro. Une fiche supprimée entre-temps reste absente.
      const missing = ids.filter((id) => !items.some((item) => item.product_id === id));
      const read = await Promise.all(
        missing.map((id) =>
          unwrap(
            api.GET("/api/v1/products/{product_id}", { params: { path: { product_id: id } } }),
          ).catch(() => null),
        ),
      );
      for (const product of read) {
        if (product) {
          items.push({
            product_id: product.id,
            name: product.name,
            description: product.description,
            sku: product.sku,
            unit: product.unit,
            qty_on_hand: "0",
          });
        }
      }
      return items;
    },
  });
  if (pendingLines && (pendingLines.length === 0 || restoredStock.data)) {
    const known = new Map((restoredStock.data ?? []).map((item) => [item.product_id, item]));
    const kept = pendingLines.flatMap((line) => {
      const product = known.get(line.productId);
      return product ? [{ product, qty: line.qty, cost: line.cost }] : [];
    });
    setPendingLines(null);
    setLines(kept);
    if (kept.length < pendingLines.length) {
      setError(t.draftLinesDropped(pendingLines.length - kept.length));
    }
  }

  const suppliers = useQuery({
    queryKey: queryKeys.suppliers.list({ delivery: true }),
    queryFn: () => unwrap(api.GET("/api/v1/suppliers", { params: { query: { page_size: 100 } } })),
  });
  const watched = useQuery({
    queryKey: queryKeys.stock.list({ delivery: "low" }),
    queryFn: async () => {
      const [low, out] = await Promise.all(
        (["low", "out"] as const).map((status) =>
          unwrap(
            api.GET("/api/v1/inventory/stock", {
              params: { query: { status, page_size: 20 } },
            }),
          ),
        ),
      );
      return [...(low?.items ?? []), ...(out?.items ?? [])];
    },
  });
  const prefill = useQuery({
    queryKey: queryKeys.stock.list({ delivery: "prefill", product_id: productId }),
    enabled: Boolean(productId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { product_id: [productId!], page_size: 1 } },
        }),
      ),
  });
  const found = useQuery({
    queryKey: queryKeys.stock.list({ delivery: "search", term }),
    enabled: term.length >= 2,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/stock", {
          params: { query: { search: term, page_size: 8 } },
        }),
      ),
  });

  // « Commander » depuis une fiche : l'article arrive déjà sur la liste (ADR 0071).
  const first = prefill.data?.items[0];
  if (!seeded && first) {
    setSeeded(true);
    const asked = parseDecimalInput(askedQty ?? "");
    const qty = asked !== null && compareDecimal(asked, "0") === 1 ? asked : "";
    setLines([{ product: lineProduct(first), qty, cost: suggestedCost(first) }]);
  }

  const add = (product: StockLine) => {
    if (lines.some((line) => line.product.product_id === product.product_id)) return;
    setLines((current) => [
      ...current,
      { product: lineProduct(product), qty: "", cost: suggestedCost(product) },
    ]);
    setSearch("");
  };

  // Scan (prompt 33, ADR 0106) : le code identifie l'article, seule la validation fait entrer
  // le stock. Les lignes lues après une réponse du serveur sont les plus récentes.
  const canCreate = usePermission({ allOf: ["products:create", "inventory:create"] });
  const [notice, setNotice] = useState<Notice | null>(null);
  const [unknown, setUnknown] = useState<string | null>(null);
  const [intakeCode, setIntakeCode] = useState<string | null>(null);
  const [scannedOnce, setScannedOnce] = useState(false);
  // Un scan attend le serveur : il part des lignes à jour à son retour, pas de celles du clic.
  const linesRef = useRef(lines);
  useEffect(() => {
    linesRef.current = lines;
  }, [lines]);
  // Après un scan, le curseur va sur la quantité reçue de la ligne (clavier numérique).
  const [focusId, setFocusId] = useState<string | null>(null);

  const place = (product: LineProduct, cost: string) => {
    const result = addScannedLine(linesRef.current, product, cost);
    setFocusId(product.product_id);
    setLines(result.lines);
    setScannedOnce(true);
    const qty = result.lines.find((line) => line.product.product_id === product.product_id)?.qty;
    setNotice({
      tone: "info",
      text: result.merged
        ? t.scanMerged(product.name, qtyWithUnit(qty ?? "1", product.unit))
        : t.scanAdded(product.name),
    });
  };

  const scan = async (raw: string) => {
    const code = cleanScannedCode(raw);
    if (!code) return;
    setNotice(null);
    setUnknown(null);
    setError(null);
    try {
      const found = await unwrap(
        api.GET("/api/v1/inventory/products/by-barcode/{code}", { params: { path: { code } } }),
      );
      if (!found.is_stock_tracked) {
        setNotice({ tone: "attention", text: t.scanUntracked(found.name) });
        return;
      }
      place(lineProduct(found), suggestedCost(found));
    } catch (failure) {
      if (failure instanceof ApiError && failure.code === "product_not_found") {
        if (failure.details.deleted_product === true) {
          setNotice({ tone: "attention", text: t.scanDeleted(code) });
        } else {
          setUnknown(code);
        }
      } else if (failure instanceof ApiError && failure.code === "invalid_barcode") {
        setNotice({ tone: "attention", text: t.scanInvalid(code) });
      } else {
        setNotice({ tone: "attention", text: errorMessage(failure) });
      }
    }
  };

  const intake: Intake | null = intakeCode
    ? {
        barcode: intakeCode,
        onDone: (product, qty, cost, byOther) => {
          setFocusId(product.product_id);
          setLines((current) =>
            current.some((line) => line.product.product_id === product.product_id)
              ? current.map((line) =>
                  line.product.product_id === product.product_id ? { ...line, qty, cost } : line,
                )
              : [...current, { product, qty, cost }],
          );
          setScannedOnce(true);
          setIntakeCode(null);
          setUnknown(null);
          setNotice({
            tone: "info",
            text: byOther ? t.scanCreatedByOther(product.name) : t.scanAdded(product.name),
          });
        },
      }
    : null;
  const patch = (index: number, change: Partial<Line>) =>
    setLines((current) => current.map((line, i) => (i === index ? { ...line, ...change } : line)));

  const total = lines.reduce((sum, line) => sum + lineTotal(line), 0n);
  const paidAmount = typedAmount(paid);
  // Le fournisseur venu de sa fiche peut être au-delà des 100 premiers : on le lit à part.
  const asked = useQuery({
    queryKey: queryKeys.suppliers.detail(askedSupplierId ?? "none"),
    enabled: Boolean(askedSupplierId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/suppliers/{supplier_id}", {
          params: { path: { supplier_id: askedSupplierId! } },
        }),
      ),
  });
  const extraSuppliers = [created, asked.data ?? null].filter(
    (item): item is { id: string; name: string } =>
      item !== null && !suppliers.data?.items.some((listed) => listed.id === item.id),
  );
  const manySuppliers = (suppliers.data?.total ?? 0) > LONG_LIST;
  const supplierChoices = [
    ...(suppliers.data?.items ?? []),
    ...extraSuppliers,
    ...(pickedSupplier ? [pickedSupplier] : []),
  ].filter((item, index, all) => all.findIndex((other) => other.id === item.id) === index);
  const supplier = supplierChoices.find((item) => item.id === supplierId);
  const validLines = lines.filter((line) => {
    const qty = parseDecimalInput(line.qty);
    // Prix d'achat facultatif (ADR 0138) : une ligne vide entre à coût inconnu.
    return qty !== null && compareDecimal(qty, "0") === 1;
  });
  const partMessage =
    paidAmount === 0n
      ? t.partEmpty
      : paidAmount >= total
        ? t.partTooMuch
        : t.partRest(formatAmount((total - paidAmount).toString(), currency));
  const unpriced = lines.some((line) => line.cost === "");
  const blocked =
    !supplier ||
    lines.length === 0 ||
    validLines.length !== lines.length ||
    (total > 0n && mode === "part" && (paidAmount === 0n || paidAmount >= total));

  const save = useMutation({
    mutationKey: SAVE_KEY,
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/inventory/deliveries", {
          body: {
            supplier_id: supplierId!,
            lines: lines.map((line) => ({
              product_id: line.product.product_id,
              qty: parseDecimalInput(line.qty) ?? "0",
              unit_cost: line.cost === "" ? null : line.cost,
            })),
            payment_mode: mode,
            paid_amount: mode === "part" ? paid : null,
            method,
            due_date: mode === "now" ? null : addDays(todayIn(timeZone), dueDays),
            ...(choosable
              ? {
                  location_id:
                    (storeIn === "reserve" ? places.reserve?.id : places.store?.id) ?? null,
                }
              : {}),
          },
          headers: idempotency.headers,
        }),
      ),
    onSuccess: (delivery) => {
      if (choosable) rememberDeliveryPlace(storeIn);
      setStoredPlace(choosable ? storeIn : null);
      draft.clear();
      idempotency.renew();
      for (const key of [
        queryKeys.stock.all,
        queryKeys.products.all,
        queryKeys.movements.all,
        queryKeys.debts.all,
        queryKeys.payments.all,
        queryKeys.dashboard,
      ]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      const who = supplier?.name ?? "";
      setDone(
        delivery.debt_id === null && compareDecimal(delivery.total, "0") !== 1
          ? t.doneNoCost(who)
          : mode === "now"
            ? t.donePaid(formatAmount(delivery.total, currency), who)
            : t.doneOwed(formatAmount(delivery.balance, currency), who, dueDays),
      );
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  const effects = stockEffects(lines);

  const addable = (watched.data ?? []).filter(
    (item) => !lines.some((line) => line.product.product_id === item.product_id),
  );
  const lineHints = hintsOf(lines.map((line) => line.product));
  const addableHints = hintsOf(addable);
  const foundHints = hintsOf(found.data?.items);

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/products", label: labels.kit.nav.stock }} tone="stock" />
      <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>

      {done ? (
        <section
          aria-live="polite"
          className="flex flex-col items-center gap-2.5 rounded-carte border border-border bg-card px-6 py-9 text-center"
        >
          <span
            aria-hidden
            className="flex size-20 items-center justify-center rounded-full bg-stock text-primary-foreground"
          >
            <Check className="size-11" strokeWidth={2.5} />
          </span>
          <h2 className="text-[26px] leading-tight font-extrabold">{t.done}</h2>
          <p className="text-lg font-semibold">{done}</p>
          <p className="text-[17px] text-muted-foreground">{t.doneStock}</p>
          {storedPlace && (
            <p className="text-[17px] font-bold">
              {labels.depot.receive.recap(placeIn(storedPlace))}
            </p>
          )}
          <Link
            href="/products"
            className="mt-2 inline-flex min-h-bouton items-center rounded-bouton bg-stock px-5 text-[17px] font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {t.seeStock}
          </Link>
        </section>
      ) : (
        <div className="flex flex-wrap items-start gap-5">
          <section className="min-w-0 flex-[3_1_500px] rounded-carte border border-border bg-card p-carte">
            {draft.restored && (
              <div className="mb-3">
                <DraftBanner
                  onClear={() => {
                    setLines([]);
                    setPendingLines(null);
                    setMode("later");
                    setPaid("");
                    setMethod("cash");
                    setDueDays(15);
                    setPlaceChoice(null);
                    setSupplierId(askedSupplierId ?? null);
                    draft.clear();
                  }}
                />
              </div>
            )}
            <p id="who" className="mb-2.5 text-libelle">
              {t.who}
            </p>
            {suppliers.isPending ? (
              <Skeleton className="h-12 w-full" />
            ) : (
              <>
                {/* Plus de 10 fournisseurs : une recherche sur le serveur (ADR 0150). */}
                {manySuppliers && (
                  <SearchList
                    inline
                    resultsWhileTyping
                    className="mb-2"
                    label={t.supplierSearch}
                    queryKey={queryKeys.suppliers.list({ delivery: true, search: true })}
                    search={async (text) =>
                      (
                        await unwrap(
                          api.GET("/api/v1/suppliers", {
                            params: { query: { search: text || undefined, page_size: 50 } },
                          }),
                        )
                      ).items
                    }
                    itemKey={(item) => item.id}
                    renderItem={(item) => item.name}
                    selectedKey={supplierId}
                    onSelect={(item) => {
                      setPickedSupplier(item);
                      setSupplierId(item.id);
                    }}
                  />
                )}
                <div role="group" aria-labelledby="who" className="flex flex-wrap gap-2">
                  {supplierChoices.map((item) => (
                    <Chip
                      key={item.id}
                      rubrique="stock"
                      className="min-h-[52px]"
                      selected={supplierId === item.id}
                      onClick={() => setSupplierId(item.id)}
                    >
                      {item.name}
                    </Chip>
                  ))}
                  <Chip
                    rubrique="stock"
                    className="min-h-[52px] border-dashed"
                    onClick={() => setCreating(true)}
                  >
                    {t.newSupplier}
                  </Chip>
                </div>
              </>
            )}

            {choosable && (
              <>
                <p id="delivery-place" className="mt-[22px] mb-2.5 text-libelle">
                  {labels.depot.receive.question}
                </p>
                <div role="group" aria-labelledby="delivery-place" className="flex flex-wrap gap-2">
                  {PLACES.map((value) => (
                    <PlaceChip
                      key={value}
                      place={value}
                      className="min-h-[52px] flex-[1_1_140px]"
                      selected={storeIn === value}
                      onClick={() => setPlaceChoice(value)}
                    >
                      {placeIn(value)}
                    </PlaceChip>
                  ))}
                </div>
              </>
            )}
            <p className="mt-[22px] mb-2.5 text-libelle">{t.what}</p>
            {lines.length === 0 && (
              <p className="border-t border-filet py-3.5 text-muted-foreground">{t.noLine}</p>
            )}
            {lines.map((line, index) => {
              const name = line.product.name;
              const stockText =
                compareDecimal(line.product.qty_on_hand, "0") === 1
                  ? qtyWithUnit(line.product.qty_on_hand, line.product.unit)
                  : t.outOfStock;
              return (
                <div
                  key={line.product.product_id}
                  className="flex flex-wrap items-end gap-3 border-t border-filet py-3.5"
                >
                  <ProductSquare name={name} />
                  <div className="min-w-0 flex-[1_1_170px] self-center">
                    <p className="font-bold">{name}</p>
                    <ProductHint
                      text={lineHints.get(line.product.product_id)}
                      name={name}
                      expandable
                    />
                    <p className="text-muted-foreground">{t.inStock(stockText)}</p>
                  </div>
                  <label className="w-[110px]">
                    <span className="mb-1 block text-petit font-semibold text-muted-foreground">
                      {t.qty}
                    </span>
                    <input
                      id={`delivery-qty-${line.product.product_id}`}
                      // Ligne ajoutée par un scan : la quantité reçue, prête à être tapée.
                      autoFocus={focusId === line.product.product_id}
                      onFocus={(event) => {
                        if (focusId === line.product.product_id) event.target.select();
                      }}
                      inputMode={quantityInputMode(line.product.unit)}
                      autoComplete="off"
                      aria-label={`${t.qty} : ${name}`}
                      value={line.qty}
                      onChange={(event) => patch(index, { qty: cleanQuantity(event.target.value) })}
                      className={cn(
                        fieldClasses("stock"),
                        "min-h-[52px] rounded-touche px-3 text-[19px] font-bold numeric",
                      )}
                    />
                  </label>
                  <label className="w-[150px]">
                    <span className="mb-1 block text-petit font-semibold text-muted-foreground">
                      {labels.purchaseCost.optional}
                    </span>
                    <input
                      inputMode="numeric"
                      autoComplete="off"
                      aria-label={`${labels.purchaseCost.optional} : ${name}`}
                      value={line.cost}
                      onChange={(event) => patch(index, { cost: cleanAmount(event.target.value) })}
                      className={cn(
                        fieldClasses("stock"),
                        "min-h-[52px] rounded-touche px-3 text-[19px] font-bold numeric",
                      )}
                    />
                  </label>
                  <span className="w-[110px] self-center text-right text-lg font-extrabold numeric">
                    {formatAmount(lineTotal(line).toString(), currency)}
                  </span>
                  <button
                    type="button"
                    aria-label={t.remove(name)}
                    onClick={() => {
                      const removed = line;
                      setLines((current) => current.filter((_, i) => i !== index));
                      showUndo({
                        message: labels.kit.lineRemoved,
                        onUndo: () => setLines((current) => insertAt(current, index, removed)),
                      });
                    }}
                    className="flex size-12 items-center justify-center rounded-touche border-2 border-input bg-card text-depenses-encre outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
                  >
                    <X className="size-[22px]" aria-hidden />
                  </button>
                </div>
              );
            })}
            <p className="mt-3 font-bold">{t.add}</p>
            <BarcodeScanButton
              onScan={(code) => void scan(code)}
              label={scannedOnce ? t.scanNext : t.scan}
              variant="stock"
              restoreFocus={false}
              className="mt-2 min-h-[56px] w-full text-lg sm:w-auto"
            />
            {notice && (
              <p
                role="status"
                className={cn(
                  "mt-3 rounded-champ px-4 py-3 font-bold",
                  notice.tone === "info"
                    ? "bg-ventes-teinte text-ventes-encre"
                    : "bg-stock-teinte text-stock-encre",
                )}
              >
                {notice.text}
              </p>
            )}
            {unknown && (
              <div
                role="status"
                className="mt-3 flex flex-col gap-2 rounded-champ bg-stock-teinte px-4 py-3 text-stock-encre"
              >
                <p className="font-bold">{canCreate ? t.scanUnknown : t.scanAskManager}</p>
                <p className="numeric">{t.scanUnknownCode(unknown)}</p>
                {canCreate && (
                  <Button
                    type="button"
                    variant="stock"
                    className="self-start"
                    onClick={() => setIntakeCode(unknown)}
                  >
                    {t.scanCreate}
                  </Button>
                )}
              </div>
            )}
            <div className="mt-2 flex flex-wrap gap-2">
              {addable.map((item) => (
                <Chip
                  key={item.product_id}
                  rubrique="stock"
                  className="min-h-[52px]"
                  onClick={() => add(item)}
                >
                  <ChoiceName name={t.addOne(item.name)} hint={addableHints.get(item.product_id)} />
                </Chip>
              ))}
            </div>
            <div className="relative mt-3">
              <Search
                className="pointer-events-none absolute top-[15px] left-4 size-5 text-muted-foreground"
                aria-hidden
              />
              <input
                type="search"
                aria-label={t.search}
                placeholder={t.search}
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
                      <ChoiceName
                        name={t.addOne(item.name)}
                        hint={foundHints.get(item.product_id)}
                      />
                    </Chip>
                  ))}
              </div>
            )}
          </section>

          <section className="flex min-w-0 flex-[2_1_340px] flex-col gap-4 rounded-carte border border-border bg-card p-carte">
            <div className="flex items-baseline justify-between rounded-champ bg-stock-teinte px-4 py-3.5">
              <span className="text-lg font-bold">{t.total}</span>
              <span className="text-[30px] leading-tight font-extrabold numeric text-stock-encre">
                {formatAmount(total.toString(), currency)}
              </span>
            </div>
            {unpriced && (
              <p className="text-petit text-muted-foreground">
                {labels.purchaseCost.help} {labels.stockScreens.delivery.partialTotal}
              </p>
            )}
            <p id="pay" className="text-libelle">
              {t.pay}
            </p>
            <div role="group" aria-labelledby="pay" className="flex flex-wrap gap-2">
              {MODES.map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={mode === value}
                  onClick={() => {
                    setMode(value);
                    setPaid("");
                  }}
                  className={cn(
                    "min-h-[60px] flex-[1_1_140px] rounded-[18px] border-2 text-[17px] font-bold",
                    "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                    mode === value
                      ? "border-stock bg-stock text-primary-foreground"
                      : "border-input bg-card text-foreground hover:bg-voile",
                  )}
                >
                  {t.modes[value]}
                </button>
              ))}
            </div>
            {mode === "part" && (
              <div>
                <label htmlFor="delivery-paid" className="mb-2.5 block text-libelle">
                  {t.givesNow}
                </label>
                <input
                  id="delivery-paid"
                  inputMode="numeric"
                  autoComplete="off"
                  placeholder={t.typeAmount}
                  value={paid}
                  onChange={(event) => setPaid(cleanAmount(event.target.value))}
                  className={cn(
                    fieldClasses("stock"),
                    "min-h-[60px] rounded-touche px-3 text-2xl font-bold numeric",
                  )}
                />
                <p role="status" className="mt-2 font-bold text-stock-encre">
                  {partMessage}
                </p>
              </div>
            )}
            {mode !== "later" && (
              <div role="group" aria-label={t.methods} className="flex flex-wrap gap-2">
                {METHODS.map((value) => (
                  <Chip
                    key={value}
                    rubrique="stock"
                    className="min-h-[52px] flex-[1_1_110px]"
                    selected={method === value}
                    onClick={() => setMethod(value)}
                  >
                    <PaymentMethodIcon method={value} size={26} />
                    {labels.paymentMethods[value]}
                  </Chip>
                ))}
              </div>
            )}
            {mode !== "now" && (
              <div>
                <p id="due" className="mb-2.5 text-libelle">
                  {t.dueTitle}
                </p>
                <div role="group" aria-labelledby="due" className="flex flex-wrap gap-2">
                  {DUE_DAYS.map((days) => (
                    <Chip
                      key={days}
                      rubrique="stock"
                      className="min-h-[52px] flex-[1_1_110px]"
                      selected={dueDays === days}
                      onClick={() => setDueDays(days)}
                    >
                      {t.due(days)}
                    </Chip>
                  ))}
                </div>
              </div>
            )}
            {!supplier && lines.length > 0 && (
              <p className="rounded-champ bg-stock-teinte px-4 py-3 font-bold text-stock-encre">
                {t.pickSupplier}
              </p>
            )}
            {effects.length > 0 && (
              <div className="rounded-champ border border-filet px-4 py-3">
                <p className="font-bold">{t.effectsTitle}</p>
                <ul aria-label={t.effectsTitle} className="mt-1 numeric">
                  {effects.map((effect) => (
                    <li key={effect}>{effect}</li>
                  ))}
                </ul>
                <p className="mt-2 text-petit text-muted-foreground">{t.costNote}</p>
              </div>
            )}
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
              {t.submit}
            </button>
          </section>
        </div>
      )}
      <Dialog open={intake !== null} onOpenChange={(open) => !open && setIntakeCode(null)}>
        <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{labels.products.newForm.intakeTitle}</DialogTitle>
            <DialogDescription>{t.scanUnknown}</DialogDescription>
          </DialogHeader>
          {intake && <NewProductForm intake={intake} />}
        </DialogContent>
      </Dialog>
      <PersonFormDialog
        kind="supplier"
        open={creating}
        onOpenChange={setCreating}
        onSaved={(saved) => {
          void queryClient.invalidateQueries({ queryKey: queryKeys.suppliers.all });
          setCreated({ id: saved.person.id, name: saved.person.name });
          setSupplierId(saved.person.id);
        }}
      />
    </div>
  );
}
