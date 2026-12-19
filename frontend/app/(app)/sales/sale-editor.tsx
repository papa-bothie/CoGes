"use client";

import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ErrorState } from "@/components/error-state";
import { FieldError } from "@/components/field-error";
import { AmountField, cleanAmount } from "@/components/kit/amount-field";
import { PaymentAmount } from "@/components/kit/payment-amount";
import { PaymentMethodChips } from "@/components/kit/payment-method-chips";
import { PaymentSplit } from "@/components/kit/payment-split";
import { CustomerPicker, type PickedCustomer } from "@/components/sales/customer-picker";
import { VatRecap } from "@/components/sales/vat-recap";
import { ToggleSwitch } from "@/components/kit/toggle-switch";
import { RecentSales } from "@/components/sales/recent-sales";
import { DraftBanner } from "@/components/draft-banner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useDraft } from "@/hooks/use-draft";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage, isApiError } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { withFrom } from "@/lib/back-target";
import { queryKeys } from "@/lib/api/queries/keys";
import { useStockFor } from "@/lib/api/queries/stock";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal, toInputDecimal } from "@/lib/decimal";
import { formatAmount, formatFigure, formatQty } from "@/lib/format";
import { dayEndIso, dayStartIso } from "@/lib/format/zoned";
import { showUndo } from "@/lib/undo-toast";
import { labels } from "@/lib/labels";
import { placeQty, reserveOfferFrom, type ReserveOffer } from "@/lib/locations";
import { productHints } from "@/lib/product-hint";
import {
  billShortcuts,
  changeDue,
  partPaymentCheck,
  partShortcuts,
  typedAmount,
  wholeUnits,
} from "@/lib/payment-amount";
import { draftOneOf, draftString } from "@/lib/drafts";
import { PAYMENT_METHODS } from "@/lib/payment-methods";
import {
  cashChange,
  checkSplit,
  splitParts,
  splitTotal,
  type SplitLine,
} from "@/lib/payment-split";
import { todayIn } from "@/lib/period";
import { displayNumber } from "@/lib/units";
import { cn } from "@/lib/utils";

import { SaleSuccess } from "./sale-success";
import { capText, ProductGrid } from "./product-grid";
import { ReserveOfferAction } from "./reserve-offer";
import { CartBar } from "./cart-bar";
import { TicketLine, type LineChange } from "./ticket-line";

type SaleDetail = Schemas["SaleDetail"];
type SaleItem = Schemas["SaleItemRead"];
type Product = Schemas["ProductRead"];
type PaymentMethod = Schemas["PaymentMethod"];
type Mode = "full" | "partial" | "credit";

/**
 * Brouillon de l'encaissement (ADR 0101) : le panier, lui, est déjà au serveur. Un par vente
 * (« new » avant le premier article) ; la clé d'idempotence voyage avec lui, pour qu'un
 * encaissement interrompu puis repris ne fasse jamais deux ventes.
 */
const DRAFT = {
  formId: "sale-payment",
  // v2 : lignes du paiement mixte (ADR 0141).
  version: 2,
  fields: ["mode", "paidInput", "given", "method", "split", "dueDate", "customer", "idem"],
  meaningful: ["mode", "paidInput", "given", "split", "dueDate", "customer"],
  keys: ["idem"],
} as const;
const CONFIRM_KEY = ["sale-editor", "confirm"];
type ConfirmBody = Omit<Schemas["SaleConfirm"], "paid_amount" | "method"> &
  Partial<Pick<Schemas["SaleConfirm"], "paid_amount" | "method">>;
type Done = { sale: SaleDetail; line: string; phone: string | null };

const MODES: readonly Mode[] = ["full", "partial", "credit"];
const t = labels.sales.editor;

/** Refus de la confirmation qui concernent le règlement plutôt qu'une ligne. */
const SETTLEMENT_ERRORS = new Set([
  "credit_limit_exceeded",
  "customer_required_for_credit",
  "overpayment",
]);

/**
 * « Nouvelle vente » de la maquette v2 (écran 02), pensée caisse : on touche des tuiles, on
 * choisit comment le client paie, on encaisse. Aucune saisie clavier n'est nécessaire.
 *
 * Le brouillon naît **côté serveur** au premier article et chaque toucher y est synchronisé
 * (ADR 0052) : les totaux affichés sont ceux du serveur, le front ne calcule aucun montant
 * de vente. Seule la confirmation touche au stock et à l'argent, sous une clé d'idempotence
 * gardée jusqu'au succès. Après la confirmation, l'écran de succès (02d).
 */
export function SaleEditor({
  saleId: initialId,
  customerId: askedCustomerId,
}: {
  saleId?: string;
  /** « Lui vendre » depuis une fiche client (écran 14) : ce client est déjà choisi. */
  customerId?: string;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { data: me } = useMe();
  const { currency } = useCompanyLocale();
  // « Dernières ventes » sous le panier, pour qui lit les ventes (ADR 0100).
  const showRecent = usePermission("sales:read");
  const timeZone = me?.company.timezone ?? "UTC";

  const [saleId, setSaleId] = useState(initialId);
  const [pendingCustomer, setPendingCustomer] = useState<PickedCustomer | null>(null);
  const [customerPhone, setCustomerPhone] = useState<string | null>(null);
  const [changingCustomer, setChangingCustomer] = useState(false);
  const [lineErrors, setLineErrors] = useState<Record<string, string>>({});
  const [articleError, setArticleError] = useState<string | null>(null);
  // Magasin court, réserve qui couvre le manque (ADR 0148) : où proposer le transfert, et
  // quoi rejouer après. `target` : « article » (grille) ou l'identifiant de la ligne.
  const [offer, setOffer] = useState<
    | (ReserveOffer & {
        target: string;
        retry: (() => void) | null;
        unit?: Schemas["ProductUnit"];
      })
    | null
  >(null);
  const [settlementError, setSettlementError] = useState<string | null>(null);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("full");
  const [paidInput, setPaidInput] = useState("");
  const [given, setGiven] = useState("");
  const [method, setMethod] = useState<PaymentMethod>("cash");
  // Paiement mixte (ADR 0141) : `null` = un seul moyen.
  const [split, setSplit] = useState<SplitLine[] | null>(null);
  const [dueDate, setDueDate] = useState("");
  const [done, setDone] = useState<Done | null>(null);
  const idempotency = useIdempotencyKey();
  // Le panier, pour la barre du téléphone (ADR 0150).
  const cartRef = useRef<HTMLElement>(null);

  // « Nouvelle vente » reprend le brouillon du jour de la même personne : un panier
  // interrompu (coupure, mauvais clic) n'est pas perdu. Une seule fois, à l'ouverture.
  const [resuming, setResuming] = useState(!initialId);
  const resume = useQuery({
    queryKey: queryKeys.sales.list({ resume: true, timeZone }),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/sales", {
          params: {
            query: {
              status: "draft",
              mine: true,
              // Le brouillon d'un devis se rouvre depuis le devis, jamais par « Nouvelle vente ».
              from_quote: false,
              date_from: dayStartIso(todayIn(timeZone), timeZone) ?? undefined,
              page_size: 1,
            },
          },
        }),
      ),
    enabled: resuming && Boolean(me),
    staleTime: 0,
  });
  const [resumedId, setResumedId] = useState<string | null>(null);
  if (resuming && resume.data) {
    setResuming(false);
    const draft = resume.data.items[0];
    if (draft && !saleId) {
      setSaleId(draft.id);
      setResumedId(draft.id);
    }
  }
  if (resuming && resume.isError) setResuming(false);
  // L'URL suit le brouillon repris, hors du rendu : le routeur de Next écoute l'historique.
  useEffect(() => {
    if (resumedId) window.history.replaceState(null, "", `/sales/${resumedId}/edit`);
  }, [resumedId]);

  // Pendant l'encaissement, puis sur l'écran « Vente enregistrée », rien n'est réécrit.
  const confirming = useIsMutating({ mutationKey: CONFIRM_KEY }) > 0;
  const draft = useDraft(
    {
      ...DRAFT,
      objectId: saleId ?? "new",
      enabled: !resuming,
      busy: confirming || done !== null,
    },
    {
      // « Tout payé » et l'espèce sont l'état de départ : ils ne font pas un brouillon.
      mode: mode === "full" ? "" : mode,
      paidInput,
      given,
      method,
      split: split ?? undefined,
      dueDate,
      customer: pendingCustomer ? { id: pendingCustomer.id, name: pendingCustomer.name } : null,
      idem: idempotency.key,
    },
    (fields) => {
      setMode(draftOneOf(fields.mode, ["partial", "credit"] as const) ?? "full");
      setPaidInput(draftString(fields.paidInput) ?? "");
      setGiven(draftString(fields.given) ?? "");
      setMethod(draftOneOf(fields.method, PAYMENT_METHODS) ?? "cash");
      setSplit(draftSplit(fields.split));
      setDueDate(draftString(fields.dueDate) ?? "");
      const customer = fields.customer as { id?: unknown; name?: unknown } | null;
      if (
        !saleId &&
        customer &&
        typeof customer.id === "string" &&
        typeof customer.name === "string"
      ) {
        setPendingCustomer({ id: customer.id, name: customer.name });
      }
      idempotency.restore(fields.idem);
    },
  );

  const sale = useQuery({
    queryKey: queryKeys.sales.detail(saleId ?? "new"),
    queryFn: () =>
      unwrap(api.GET("/api/v1/sales/{sale_id}", { params: { path: { sale_id: saleId! } } })),
    enabled: Boolean(saleId),
  });
  const data = sale.data;
  const items = useMemo(() => data?.items ?? [], [data]);
  const lineHints = useMemo(
    () =>
      productHints(
        items.map((item) => ({
          id: item.id,
          name: item.product_name,
          description: item.product_description,
          sku: item.sku,
        })),
      ),
    [items],
  );
  const productIds = useMemo(() => items.map((item) => item.product_id), [items]);
  const stock = useStockFor(productIds);
  const mutating = useIsMutating({ mutationKey: ["sale-editor"] }) > 0;

  // Une vente confirmée ou annulée ne se modifie plus : on montre son détail (sauf juste
  // après l'encaissement, où l'écran de succès prend la place).
  useEffect(() => {
    if (data && data.status !== "draft" && !done) router.replace(`/sales/${data.id}`);
  }, [data, done, router]);

  const refresh = (id: string) =>
    queryClient.invalidateQueries({ queryKey: queryKeys.sales.detail(id) });

  const ensureSale = async (): Promise<string> => {
    if (saleId) return saleId;
    const created = await unwrap(
      api.POST("/api/v1/sales", { body: { customer_id: pendingCustomer?.id ?? null } }),
    );
    queryClient.setQueryData(queryKeys.sales.detail(created.id), created);
    setSaleId(created.id);
    // L'URL suit le brouillon sans remonter le composant : un rechargement le reprend.
    window.history.replaceState(null, "", `/sales/${created.id}/edit`);
    void queryClient.invalidateQueries({ queryKey: queryKeys.sales.all, exact: false });
    return created.id;
  };

  const addItem = useMutation({
    mutationKey: ["sale-editor", "add"],
    meta: { toastError: false },
    mutationFn: async (product: Product) => {
      const id = await ensureSale();
      await unwrap(
        api.POST("/api/v1/sales/{sale_id}/items", {
          params: { path: { sale_id: id } },
          body: { product_id: product.id, qty: "1", discount: "0" },
        }),
      );
      return id;
    },
    onMutate: () => {
      setArticleError(null);
      setOffer(null);
    },
    onSuccess: (id) => refresh(id),
    onError: (error, product) => {
      setArticleError(errorMessage(error));
      const found = reserveOfferFrom(error);
      if (found) {
        setOffer({
          ...found,
          target: "article",
          unit: product.unit,
          retry: () => addItem.mutate(product),
        });
      }
    },
  });

  const updateItem = useMutation({
    mutationKey: ["sale-editor", "update"],
    meta: { toastError: false },
    mutationFn: ({ itemId, change }: { itemId: string; change: LineChange }) =>
      unwrap(
        api.PATCH("/api/v1/sales/{sale_id}/items/{item_id}", {
          params: { path: { sale_id: saleId!, item_id: itemId } },
          body: change,
        }),
      ),
    onMutate: ({ itemId }) => {
      setLineErrors((current) => without(current, itemId));
      setOffer((current) => (current?.target === itemId ? null : current));
    },
    onError: (error, variables) => {
      setLineErrors((current) => ({ ...current, [variables.itemId]: errorMessage(error) }));
      const found = reserveOfferFrom(error);
      if (found) {
        setOffer({
          ...found,
          target: variables.itemId,
          retry: () => updateItem.mutate(variables),
        });
      }
    },
    onSettled: () => saleId && refresh(saleId),
  });

  // Retirer une ligne, vider le panier, puis « Annuler » (prompt 50, bloc P, ADR 0150) :
  // suppression tout de suite côté serveur, puis recréation à l'identique. « Encaisser »
  // attend la fin d'une annulation en cours (même famille de mutations, `busy`).
  const restoreItems = useMutation({
    mutationKey: ["sale-editor", "restore"],
    meta: { toastError: false },
    mutationFn: ({ id, lines, key }: { id: string; lines: SaleItem[]; key: string }) =>
      unwrap(
        api.POST("/api/v1/sales/{sale_id}/items/restore", {
          params: { path: { sale_id: id } },
          body: { items: lines.map(restorable) },
          headers: { "Idempotency-Key": key },
        }),
      ),
    onMutate: () => setArticleError(null),
    onSuccess: (restored, { lines }) => {
      if (restored.refused.length === 0) return;
      // Le stock a changé entre-temps : le message habituel, ligne par ligne.
      setArticleError(
        restored.refused
          .map((refusal) => {
            const name =
              lines.find((line) => line.product_id === refusal.product_id)?.product_name ?? "";
            return t.restoreRefused(name, refusal.message);
          })
          .join(" "),
      );
    },
    onError: (error) => setArticleError(errorMessage(error)),
    onSettled: (_, __, { id }) => refresh(id),
  });

  const offerUndo = (message: string, id: string, lines: SaleItem[]) => {
    const key = crypto.randomUUID();
    showUndo({ message, onUndo: () => restoreItems.mutate({ id, lines, key }) });
  };

  const removeItem = useMutation({
    mutationKey: ["sale-editor", "remove"],
    mutationFn: (item: SaleItem) =>
      unwrap(
        api.DELETE("/api/v1/sales/{sale_id}/items/{item_id}", {
          params: { path: { sale_id: saleId!, item_id: item.id } },
        }),
      ),
    onSuccess: (_, item) => {
      setLineErrors((current) => without(current, item.id));
      if (saleId) offerUndo(t.lineRemoved, saleId, [item]);
    },
    onSettled: () => saleId && refresh(saleId),
  });

  const clearCart = useMutation({
    mutationKey: ["sale-editor", "clear"],
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/v1/sales/{sale_id}/items", {
          params: { path: { sale_id: id } },
          headers: { "Idempotency-Key": crypto.randomUUID() },
        }),
      ),
    onSuccess: (cleared, id) => {
      setLineErrors({});
      setOffer(null);
      if (cleared.items.length > 0) offerUndo(t.cartCleared, id, cleared.items);
    },
    onSettled: (_, __, id) => refresh(id),
  });

  const setCustomer = useMutation({
    mutationKey: ["sale-editor", "customer"],
    mutationFn: (customer: PickedCustomer | null) =>
      unwrap(
        api.PATCH("/api/v1/sales/{sale_id}", {
          params: { path: { sale_id: saleId! } },
          body: { customer_id: customer?.id ?? null },
        }),
      ),
    onSuccess: (updated) => queryClient.setQueryData(queryKeys.sales.detail(updated.id), updated),
  });

  // « Avec TVA » pour cette vente seulement (ADR 0147) : le serveur recalcule les lignes.
  // Sans brouillon encore, le cocher l'ouvre : le choix vit avec la vente.
  const vatMode = me?.company?.tax_mode === "business";
  const setWithVat = useMutation({
    mutationKey: ["sale-editor", "with-vat"],
    mutationFn: async (withVat: boolean) => {
      const id = await ensureSale();
      return unwrap(
        api.PATCH("/api/v1/sales/{sale_id}", {
          params: { path: { sale_id: id } },
          body: { with_vat: withVat },
        }),
      );
    },
    onSuccess: (updated) => queryClient.setQueryData(queryKeys.sales.detail(updated.id), updated),
  });

  const chooseCustomer = (customer: PickedCustomer | null) => {
    setSettlementError(null);
    setChangingCustomer(false);
    setCustomerPhone(customer?.phone ?? null);
    if (saleId) setCustomer.mutate(customer);
    else setPendingCustomer(customer);
  };

  // Le client venu de sa fiche se pose une fois le brouillon du jour repris (ou non).
  const asked = useQuery({
    queryKey: queryKeys.customers.detail(askedCustomerId ?? "none"),
    enabled: Boolean(askedCustomerId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/customers/{customer_id}", {
          params: { path: { customer_id: askedCustomerId! } },
        }),
      ),
  });
  const askedApplied = useRef(false);
  const saleLoaded = Boolean(sale.data);
  useEffect(() => {
    if (askedApplied.current || resuming || !asked.data || (saleId && !saleLoaded)) return;
    askedApplied.current = true;
    chooseCustomer({ id: asked.data.id, name: asked.data.name, phone: asked.data.phone });
    // `chooseCustomer` change à chaque rendu ; seule l'arrivée du client compte.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resuming, asked.data, saleId, saleLoaded]);

  /** Toucher une tuile : 1 de plus, ou une nouvelle ligne. */
  const addProduct = (product: Product) => {
    const existing = items.find((item) => item.product_id === product.id);
    if (!existing) {
      addItem.mutate(product);
      return;
    }
    const next = (wholeUnits(existing.qty) + 1n).toString();
    updateItem.mutate({ itemId: existing.id, change: { qty: next } });
  };

  const inCart = useMemo(
    () => new Map(items.map((item) => [item.product_id, toInputDecimal(item.qty)])),
    [items],
  );

  // Avec une Réserve, on vend depuis le Magasin seul (ADR 0148) : c'est lui qui limite.
  const places = useStockPlaces();
  const sellable = useCallback(
    (line: { qty_on_hand: string; locations?: Schemas["LocationQty"][] }) =>
      places.hasReserve ? placeQty(line, "store") : line.qty_on_hand,
    [places.hasReserve],
  );

  const shortProducts = useMemo(() => {
    const short = new Set<string>();
    for (const item of items) {
      const line = stock.data?.get(item.product_id);
      if (line && compareDecimal(item.qty, sellable(line)) === 1) short.add(item.product_id);
    }
    return short;
  }, [items, stock.data, sellable]);

  const total = wholeUnits(data?.total);
  const partCheck = partPaymentCheck(paidInput, total, currency);
  const change = changeDue(typedAmount(given), total);
  // Client rapide d'un devis (ADR 0136) : nommé ici, sa fiche naît à l'encaissement.
  const quickCustomer = saleId ? (data?.pending_customer_name ?? null) : null;
  const customerName = saleId ? (data?.customer_name ?? quickCustomer) : pendingCustomer?.name;
  const customerId = saleId ? data?.customer_id : pendingCustomer?.id;
  // Plusieurs moyens : tout payé exige la somme exacte, « une partie » laisse une dette.
  const splitOn = split !== null && mode !== "credit";
  const splitCheck = splitOn ? checkSplit(split, total, { exact: mode === "full" }) : null;
  const splitSum = split ? splitTotal(split) : 0n;
  const splitError = splitCheck?.error ? splitMessage(splitCheck, total, currency) : null;
  const splitChange = splitOn && mode === "full" ? cashChange(split, given) : null;
  const needCustomer = mode !== "full" && !customerId && !quickCustomer;

  const paidAmount = (): string | null => {
    if (!data) return null;
    if (mode === "full") return data.total;
    if (mode === "credit") return "0";
    return partCheck.ok ? paidInput : null;
  };

  const successLine = (confirmed: SaleDetail): string => {
    const name = confirmed.customer_name ?? "";
    if (mode === "full" && splitOn && split.length > 1) {
      const names = split.map((line) => labels.paymentMethods[line.method].toLowerCase());
      return t.success.paid.mixed(`${names.slice(0, -1).join(", ")} et ${names.at(-1)}`);
    }
    if (mode === "full") {
      return method === "cash" || method === "wave" || method === "orange_money"
        ? t.success.paid[method]
        : t.success.paid.other(labels.paymentMethods[method]);
    }
    const amount = formatAmount(confirmed.balance, currency);
    return mode === "partial" ? t.success.owesStill(name, amount) : t.success.owes(name, amount);
  };

  const confirm = useMutation({
    mutationKey: CONFIRM_KEY,
    meta: { toastError: false },
    // `paid_amount` et `method` ont une valeur par défaut côté serveur : le paiement mixte
    // les omet (les deux formes ensemble sont refusées, ADR 0141).
    mutationFn: (body: ConfirmBody) =>
      unwrap(
        api.POST("/api/v1/sales/{sale_id}/confirm", {
          params: { path: { sale_id: saleId! } },
          // Le contrat déclare requis ce que le serveur remplit par défaut.
          body: body as Schemas["SaleConfirm"],
          headers: idempotency.headers,
        }),
      ),
    onMutate: () => {
      setConfirmError(null);
      setSettlementError(null);
    },
    onSuccess: (confirmed: SaleDetail) => {
      draft.clear();
      idempotency.renew();
      setDone({
        sale: confirmed,
        line: successLine(confirmed),
        phone: customerPhone ?? data?.pending_customer_phone ?? null,
      });
      queryClient.setQueryData(queryKeys.sales.detail(confirmed.id), confirmed);
      for (const key of [queryKeys.sales.all, queryKeys.stock.all, queryKeys.dashboard]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      void queryClient.invalidateQueries({ queryKey: queryKeys.products.all });
    },
    onError: (error) => {
      if (isApiError(error) && error.code === "insufficient_stock") {
        const productId = String(error.details.product_id ?? "");
        const item = items.find((line) => line.product_id === productId);
        if (item) {
          // Les mots du serveur : « Il n'en reste que 3 sacs. » (ADR 0109).
          setLineErrors((current) => ({ ...current, [item.id]: error.message }));
          const found = reserveOfferFrom(error);
          // À la confirmation, rien à rejouer de soi-même : le transfert fait, on revalide.
          if (found) setOffer({ ...found, target: item.id, retry: null });
          void queryClient.invalidateQueries({ queryKey: queryKeys.stock.all });
          return;
        }
      }
      if (isApiError(error) && SETTLEMENT_ERRORS.has(error.code)) {
        setSettlementError(error.message);
        return;
      }
      setConfirmError(errorMessage(error));
    },
  });

  const submitConfirm = () => {
    if (splitOn) {
      if (splitError || splitSum === 0n) return;
      confirm.mutate({
        payments: splitParts(split),
        due_date: mode !== "full" && dueDate ? dayEndIso(dueDate, timeZone) : null,
      });
      return;
    }
    const paid = paidAmount();
    if (paid === null) {
      setSettlementError(labels.sales.invalidNumber);
      return;
    }
    confirm.mutate({
      paid_amount: paid,
      method: mode === "credit" ? "cash" : method,
      due_date: mode !== "full" && dueDate ? dayEndIso(dueDate, timeZone) : null,
    });
  };

  const startNewSale = () => {
    setDone(null);
    setSaleId(undefined);
    setPendingCustomer(null);
    setCustomerPhone(null);
    setMode("full");
    setMethod("cash");
    setSplit(null);
    setPaidInput("");
    setGiven("");
    setDueDate("");
    setLineErrors({});
    window.history.replaceState(null, "", "/sales/new");
  };

  if (done) {
    return (
      <SaleSuccess
        sale={done.sale}
        line={done.line}
        phone={done.phone}
        shop={me?.company.name ?? ""}
        timeZone={timeZone}
        currency={currency}
        onNewSale={startNewSale}
      />
    );
  }

  if (saleId && sale.isError) {
    return <ErrorState error={sale.error} onRetry={() => void sale.refetch()} />;
  }

  const loadingDraft = resuming || (Boolean(saleId) && sale.isPending);
  const busy = mutating || sale.isFetching;
  const blocked =
    !data ||
    items.length === 0 ||
    shortProducts.size > 0 ||
    needCustomer ||
    (splitOn ? Boolean(splitError) || splitSum === 0n : mode === "partial" && !partCheck.ok);
  const ctaLabel =
    mode === "credit"
      ? t.saveCredit
      : t.encash(
          formatAmount(
            splitOn
              ? splitSum.toString()
              : mode === "partial"
                ? paidInput || "0"
                : (data?.total ?? "0"),
            currency,
          ),
        );

  return (
    <div className="mx-auto flex max-w-[1192px] flex-wrap items-start gap-5">
      <div className="flex min-w-0 flex-[3_1_560px] flex-col gap-2">
        <ProductGrid
          inCart={inCart}
          onAdd={addProduct}
          disabled={addItem.isPending || loadingDraft || confirm.isPending}
          currency={currency}
        />
        <FieldError message={articleError} />
        {offer?.target === "article" && (
          <ReserveOfferAction
            offer={offer}
            unit={offer.unit ?? stock.data?.get(offer.productId)?.unit}
            onMoved={() => {
              const retry = offer.retry;
              setOffer(null);
              setArticleError(null);
              retry?.();
            }}
          />
        )}
      </div>

      {/* Colonne de droite dès 1024 px, sous la grille sur téléphone : le panier d'abord, les
          dernières ventes ensuite, pour ne jamais éloigner le bouton d'encaissement. */}
      <div className="flex min-w-0 flex-[2_1_360px] flex-col gap-5">
        <aside
          ref={cartRef}
          tabIndex={-1}
          aria-label={labels.sales.receipt}
          className="flex min-w-0 flex-col gap-[18px] rounded-carte border border-border bg-card p-5 outline-none"
        >
          {data?.corrects_sale && (
            <p className="rounded-champ bg-voile px-4 py-3 text-libelle">
              {labels.sales.correction.editorBanner(displayNumber(data.corrects_sale.sale_no))}
            </p>
          )}
          {draft.restored && (
            <DraftBanner
              onClear={() => {
                setMode("full");
                setPaidInput("");
                setGiven("");
                setMethod("cash");
                setDueDate("");
                if (!saleId) setPendingCustomer(null);
                draft.clear();
              }}
            />
          )}
          <div>
            <p className="mb-2 text-libelle">{t.client}</p>
            {changingCustomer ? (
              <CustomerPicker
                onSelect={chooseCustomer}
                disabled={setCustomer.isPending}
                currency={currency}
                autoOpen
              />
            ) : (
              <button
                type="button"
                onClick={() => setChangingCustomer(true)}
                disabled={setCustomer.isPending || loadingDraft}
                className={cn(
                  "flex min-h-16 w-full items-center gap-3 rounded-champ border-2 border-clients bg-clients-teinte px-3 py-2 text-left text-foreground",
                  "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                )}
              >
                <span
                  aria-hidden
                  className="flex size-11 shrink-0 items-center justify-center rounded-full bg-clients font-bold text-primary-foreground"
                >
                  {customerName ? <InitialsOf name={customerName} /> : "·"}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-bold">
                    {customerName ?? labels.kit.walkIn}
                  </span>
                  <span className="block text-muted-foreground">
                    {customerName
                      ? (customerPhone ?? data?.pending_customer_phone ?? "")
                      : t.walkInHint}
                  </span>
                </span>
                <span className="font-bold text-clients-encre">{t.change}</span>
              </button>
            )}
          </div>

          {data?.quote_id && <QuoteOrigin quoteId={data.quote_id} />}
          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <p className="text-libelle">{t.cart}</p>
              {items.length > 0 && saleId && (
                <button
                  type="button"
                  onClick={() => clearCart.mutate(saleId)}
                  disabled={clearCart.isPending || confirm.isPending}
                  className="inline-flex min-h-cible items-center gap-2 rounded-touche px-3 font-bold text-danger-ink outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <Trash2 className="size-5" aria-hidden />
                  {t.clearCart}
                </button>
              )}
            </div>
            {loadingDraft ? (
              <Skeleton className="h-24 w-full" />
            ) : items.length === 0 ? (
              <p className="rounded-[18px] border-2 border-dashed border-input px-2 py-7 text-center text-libelle font-normal text-muted-foreground">
                {t.emptyCart}
              </p>
            ) : (
              items.map((item) => {
                const line = stock.data?.get(item.product_id);
                const short = shortProducts.has(item.product_id);
                const overStock =
                  data?.quote_id && short && line
                    ? labels.quotes.overStock(formatQty(sellable(line)), formatQty(item.qty))
                    : undefined;
                return (
                  <div key={item.id}>
                    <TicketLine
                      item={item}
                      hint={lineHints.get(item.id)}
                      currency={currency}
                      disabled={confirm.isPending}
                      left={line?.is_stock_tracked ? sellable(line) : null}
                      unit={line?.unit}
                      error={
                        lineErrors[item.id] ??
                        (short && line ? capText(sellable(line), line.unit) : undefined)
                      }
                      onChange={(lineChange) =>
                        updateItem.mutate({ itemId: item.id, change: lineChange })
                      }
                      onRemove={() => removeItem.mutate(item)}
                    />
                    {offer?.target === item.id && (
                      <ReserveOfferAction
                        offer={offer}
                        unit={line?.unit}
                        onMoved={() => {
                          const retry = offer.retry;
                          setOffer(null);
                          setLineErrors((current) => without(current, item.id));
                          retry?.();
                        }}
                      />
                    )}
                    {overStock && line && (
                      <StockChoices
                        message={overStock}
                        lowerLabel={labels.quotes.lowerTo(formatQty(sellable(line)))}
                        canLower={compareDecimal(sellable(line), "0") === 1}
                        onLower={() =>
                          updateItem.mutate({
                            itemId: item.id,
                            change: { qty: toInputDecimal(sellable(line)) },
                          })
                        }
                        receiveHref={withFrom(
                          `/inventory/receive?product=${item.product_id}`,
                          `/sales/${saleId}/edit`,
                        )}
                      />
                    )}
                  </div>
                );
              })
            )}
          </div>

          {vatMode && (
            <ToggleSwitch
              label={labels.vat.withVat}
              description={labels.vat.withVatHint}
              checked={Boolean(data?.with_vat)}
              disabled={setWithVat.isPending || loadingDraft}
              onCheckedChange={(value) => setWithVat.mutate(value)}
            />
          )}
          {data && <VatRecap sale={data} currency={currency} className="px-[18px]" />}

          <div className="flex items-baseline justify-between rounded-[18px] bg-ventes-teinte px-[18px] py-4">
            <span className="text-xl font-bold">
              {data?.with_vat ? labels.vat.totalTtc : t.total}
            </span>
            <span
              aria-live="polite"
              aria-busy={busy}
              className="text-[36px] leading-tight font-extrabold numeric text-ventes-encre"
            >
              {formatAmount(data?.total ?? "0", currency)}
            </span>
          </div>

          <div>
            <p id="pays" className="mb-2 text-libelle">
              {t.customerPays}
            </p>
            <div role="group" aria-labelledby="pays" className="flex flex-wrap gap-2">
              {MODES.map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={mode === value}
                  onClick={() => {
                    setMode(value);
                    setPaidInput("");
                    setGiven("");
                    setSettlementError(null);
                  }}
                  className={cn(
                    "min-h-16 flex-[1_1_140px] rounded-[18px] border-2 px-3 py-2 text-libelle",
                    "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                    mode === value
                      ? "border-ventes bg-ventes text-primary-foreground"
                      : "border-input bg-card text-foreground hover:bg-voile",
                  )}
                >
                  {labels.sales.settlementModes[value]}
                </button>
              ))}
            </div>
          </div>

          {splitOn && splitCheck ? (
            <PaymentSplit
              lines={split}
              onChange={(lines) => {
                setSplit(lines);
                setSettlementError(null);
              }}
              check={splitCheck}
              restText={
                mode === "full" ? labels.payment.split.restToCover : labels.payment.split.restCredit
              }
              errorText={splitError}
              currency={currency}
            />
          ) : (
            mode !== "credit" && (
              <PaymentMethodChips
                value={method}
                onChange={setMethod}
                label={t.methods}
                hideLabel
                stretch
                tone="teinte"
              />
            )
          )}
          {mode !== "credit" && total > 0n && (
            <button
              type="button"
              onClick={() => {
                setSplit(
                  split
                    ? null
                    : [
                        {
                          method,
                          amount:
                            mode === "full" ? total.toString() : partCheck.ok ? paidInput : "",
                        },
                      ],
                );
                setGiven("");
                setSettlementError(null);
              }}
              className="min-h-11 self-start font-semibold text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
            >
              {split ? labels.payment.split.close : labels.payment.split.open}
            </button>
          )}

          {splitOn && mode === "full" && split.some((line) => line.method === "cash") && (
            <div>
              <AmountField
                label={labels.payment.split.cashGives}
                size="rendu"
                value={given}
                onChange={setGiven}
              />
              {splitChange !== null && (
                <p
                  role="status"
                  className="mt-2.5 flex items-baseline justify-between rounded-champ bg-argent-teinte px-4 py-3"
                >
                  <span className="font-bold">{labels.payment.change}</span>
                  <span className="text-[26px] font-extrabold numeric text-argent-encre">
                    {formatAmount(splitChange.toString(), currency)}
                  </span>
                </p>
              )}
            </div>
          )}

          {!splitOn && mode === "full" && method === "cash" && total > 0n && (
            <div>
              <p id="donne" className="mb-2 text-libelle">
                {labels.payment.customerGives}
              </p>
              <div role="group" aria-labelledby="donne" className="flex flex-wrap gap-2">
                {billShortcuts(total, currency).map((bill) => (
                  <button
                    key={bill.value}
                    type="button"
                    aria-pressed={given === bill.value}
                    onClick={() => setGiven(cleanAmount(bill.value))}
                    className={cn(
                      "min-h-cible flex-[1_1_90px] rounded-full border-2 px-[18px] font-semibold numeric",
                      "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                      given === bill.value
                        ? "border-ventes bg-ventes-teinte text-ventes-encre"
                        : "border-input bg-card text-foreground hover:bg-voile",
                    )}
                  >
                    {bill.value === total.toString()
                      ? bill.label
                      : formatFigure(bill.value, currency)}
                  </button>
                ))}
              </div>
              <div className="mt-2">
                <AmountField
                  label={labels.payment.otherGiven}
                  hideLabel
                  placeholder={labels.payment.otherGivenPlaceholder}
                  size="rendu"
                  value={
                    billShortcuts(total, currency).some((bill) => bill.value === given) ? "" : given
                  }
                  onChange={setGiven}
                />
              </div>
              {change !== null && (
                <p
                  role="status"
                  className="mt-2.5 flex items-baseline justify-between rounded-champ bg-argent-teinte px-4 py-3"
                >
                  <span className="font-bold">{labels.payment.change}</span>
                  <span className="text-[26px] font-extrabold numeric text-argent-encre">
                    {formatAmount(change.toString(), currency)}
                  </span>
                </p>
              )}
            </div>
          )}

          {!splitOn && mode === "partial" && total > 0n && (
            <PaymentAmount
              id="paid-amount"
              label={labels.payment.givesNow}
              placeholder={labels.payment.typeAmount}
              value={paidInput}
              onChange={setPaidInput}
              shortcuts={partShortcuts(total, currency)}
              check={partCheck}
              okRubrique="stock"
            />
          )}

          {mode !== "full" && customerId && (
            <div className="space-y-1.5">
              <Label htmlFor="due-date" className="text-libelle">
                {labels.sales.dueDate}
              </Label>
              <Input
                id="due-date"
                type="date"
                value={dueDate}
                onChange={(event) => setDueDate(event.target.value)}
                className="h-12 rounded-champ border-2 text-corps"
              />
            </div>
          )}

          {needCustomer && items.length > 0 && (
            <p className="rounded-champ bg-stock-teinte px-4 py-3 font-bold text-stock-encre">
              {t.needCustomer}
            </p>
          )}
          <FieldError message={settlementError} />

          <Button
            variant="ventes"
            size="principal"
            className="w-full text-[21px] font-bold disabled:bg-ventes/45 disabled:opacity-100"
            disabled={blocked || busy || confirm.isPending}
            onClick={submitConfirm}
          >
            {confirm.isPending ? (
              <Loader2 className="size-[26px] animate-spin" aria-hidden />
            ) : (
              <Check className="size-[26px]" aria-hidden />
            )}
            {ctaLabel}
          </Button>
          {shortProducts.size > 0 && (
            <p className="text-sm text-danger-ink">{labels.sales.confirmBlocked}</p>
          )}
          <FieldError message={confirmError} />
        </aside>
        {showRecent && <RecentSales currency={currency} timeZone={timeZone} />}
      </div>
      <CartBar
        count={items.length}
        total={formatAmount(data?.total ?? "0", currency)}
        cart={cartRef}
      />
    </div>
  );
}

/** « Vente du devis n° 12 » : d'où vient ce brouillon, et le chemin pour y revenir. */
function QuoteOrigin({ quoteId }: { quoteId: string }) {
  const quote = useQuery({
    queryKey: queryKeys.quotes.detail(quoteId),
    queryFn: () =>
      unwrap(api.GET("/api/v1/quotes/{quote_id}", { params: { path: { quote_id: quoteId } } })),
  });
  if (!quote.data) return null;
  return (
    <Link
      href={`/sales/quotes/${quoteId}`}
      className="rounded-[18px] bg-ventes-teinte px-[18px] py-3 font-bold text-ventes-encre underline-offset-4 hover:underline"
    >
      {labels.quotes.fromQuote(displayNumber(quote.data.quote_no))}
    </Link>
  );
}

/**
 * Ligne d'un devis au-delà du stock (ADR 0136) : « Stock insuffisant : 10 disponibles sur
 * 15 », puis baisser la quantité ou aller recevoir de la marchandise et revenir. La vente
 * ne se confirme jamais au-delà du stock.
 */
function StockChoices({
  message,
  lowerLabel,
  canLower,
  onLower,
  receiveHref,
}: {
  message: string;
  lowerLabel: string;
  canLower: boolean;
  onLower: () => void;
  receiveHref: string;
}) {
  return (
    <div
      role="alert"
      className="mb-2 flex flex-col gap-2 rounded-champ bg-stock-teinte px-3 py-2.5"
    >
      <p className="font-bold text-stock-encre">{message}</p>
      <div className="flex flex-wrap gap-2">
        {canLower && (
          <button
            type="button"
            onClick={onLower}
            className="inline-flex min-h-12 items-center rounded-champ border-2 border-input bg-card px-4 font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {lowerLabel}
          </button>
        )}
        <Link
          href={receiveHref}
          className="inline-flex min-h-12 items-center rounded-champ border-2 border-input bg-card px-4 font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {labels.quotes.receiveStock}
        </Link>
      </div>
    </div>
  );
}

function InitialsOf({ name }: { name: string }) {
  return (
    <>
      {name
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((word) => word.charAt(0).toLocaleUpperCase("fr-FR"))
        .join("")}
    </>
  );
}

/** Une ligne retirée, telle que « Annuler » la renvoie (ADR 0150). */
function restorable(item: SaleItem): Schemas["SaleItemRestore"] {
  return {
    product_id: item.product_id,
    qty: item.qty,
    unit_price: item.unit_price,
    price_reason: item.price_changed ? item.price_reason : null,
    discount: item.discount,
    created_at: item.created_at!,
  };
}

function without(record: Record<string, string>, key: string): Record<string, string> {
  const next = { ...record };
  delete next[key];
  return next;
}

/** Le refus d'un paiement mixte à la caisse, en mots (ADR 0141). */
function splitMessage(
  check: ReturnType<typeof checkSplit>,
  total: bigint,
  currency: string,
): string | null {
  const t = labels.payment.split.errors;
  const money = (value: bigint) => formatAmount(value.toString(), currency);
  switch (check.error) {
    case "empty_line":
      return t.empty_line;
    case "duplicate":
      return t.duplicate;
    case "too_much":
      return t.too_much(money(total));
    case "not_equal":
      return t.not_equal(money(check.total), money(total));
    default:
      return null;
  }
}

function draftSplit(value: unknown): SplitLine[] | null {
  if (!Array.isArray(value) || value.length === 0) return null;
  const lines = value.filter(
    (line): line is SplitLine =>
      !!line &&
      typeof line === "object" &&
      PAYMENT_METHODS.includes((line as SplitLine).method) &&
      typeof (line as SplitLine).amount === "string" &&
      /^\d*$/.test((line as SplitLine).amount),
  );
  return lines.length ? lines.slice(0, 4) : null;
}
