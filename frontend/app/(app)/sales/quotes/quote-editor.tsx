"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Loader2, Plus, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { FieldError } from "@/components/field-error";
import { ProductSquare } from "@/components/kit/list-row";
import { fieldClasses } from "@/components/kit/rubrique";
import { CustomerPicker, type PickedCustomer } from "@/components/sales/customer-picker";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { ToggleSwitch } from "@/components/kit/toggle-switch";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { insertAt, showUndo } from "@/lib/undo-toast";
import { displayNumber, quantityInputMode } from "@/lib/units";
import { cn } from "@/lib/utils";

type QuoteDetail = Schemas["QuoteDetail"];
type Product = Schemas["ProductRead"];

const t = labels.quotes.editor;

/** Une ligne en cours de saisie : chaînes telles que tapées, jamais de float. */
export type EditLine = {
  key: string;
  productId: string;
  name: string;
  qty: string;
  price: string;
  discount: string;
  /** Unité de l'article : le pavé du téléphone de la quantité (ADR 0150). */
  unit?: string;
};

/** « 1 500 » ou « 1500,5 » → « 1500.5 » ; vide si ce n'est pas un nombre positif. */
export function cleanNumber(value: string): string {
  const cleaned = value.replace(/[\s  ]/g, "").replace(",", ".");
  return /^\d+(\.\d+)?$/.test(cleaned) ? cleaned : "";
}

/** Ce que le serveur reçoit pour les lignes : prix vide = prix du catalogue. */
export function linesPayload(lines: readonly EditLine[]) {
  return lines.map((line) => ({
    product_id: line.productId,
    qty: cleanNumber(line.qty) || "1",
    unit_price: cleanNumber(line.price) || null,
    discount: cleanNumber(line.discount) || "0",
  }));
}

export type GlobalKind = "amount" | "percent";

/** « 12,5 » (en %) → « 0.125 » : la virgule déplacée dans la chaîne, jamais de float. */
export function percentToRate(percent: string): string {
  const cleaned = cleanNumber(percent);
  if (!cleaned) return "";
  const [integer = "0", fraction = ""] = cleaned.split(".");
  const padded = integer.padStart(3, "0");
  return `${padded.slice(0, -2)}.${padded.slice(-2)}${fraction}`;
}

/** « 0.1250 » → « 12,5 » : le taux du serveur relu en pourcentage pour la saisie. */
export function rateToPercent(rate: string): string {
  const [integer = "0", fraction = ""] = rate.split(".");
  const digits = fraction.padEnd(2, "0");
  const whole = String(Number(`${integer}${digits.slice(0, 2)}`));
  const rest = digits.slice(2).replace(/0+$/, "");
  return rest ? `${whole},${rest}` : whole;
}

/** Ce que le champ de la remise globale donne : rien, une remise, ou une saisie refusée. */
export type GlobalDiscountInput =
  { amount: string } | { rate: string } | null | "invalid" | "too_high";

/**
 * La remise globale envoyée au serveur : `null` si le champ est vide ou nul, sinon un
 * montant ou un taux. « 10 % » et « 5 000 F » se lisent ; tout autre texte, ou plus de
 * deux décimales, est refusé (`invalid`) plutôt qu'effacé en silence ; plus de 100 % :
 * `too_high`.
 */
export function globalDiscountPayload(kind: GlobalKind, value: string): GlobalDiscountInput {
  const unit = kind === "percent" ? /%$/ : /(f|fcfa)$/i;
  const typed = cleanNumber(value) ? value : value.replace(/\s/g, "").replace(unit, "");
  if (!typed.trim()) return null;
  const cleaned = cleanNumber(typed);
  if (!cleaned || /\.\d{3,}$/.test(cleaned)) return "invalid";
  if (/^0+(\.0+)?$/.test(cleaned)) return null;
  if (kind === "amount") return { amount: cleaned };
  const rate = percentToRate(cleaned);
  return Number(rate) > 1 ? "too_high" : { rate };
}

function fromDetail(detail: QuoteDetail): EditLine[] {
  return detail.lines.map((line) => ({
    key: line.id,
    productId: line.product_id,
    name: line.label,
    unit: line.unit,
    qty: line.qty,
    price: line.unit_price,
    discount: line.discount,
  }));
}

/**
 * Éditeur d'un devis (ADR 0136), même ergonomie que la vente : un client (enregistré, ou
 * nouveau avec son nom et son téléphone, sans fiche avant la vente), des articles du
 * catalogue avec quantité, prix et remise de ligne, la validité et une note. Les totaux
 * affichés sont ceux du serveur après l'enregistrement ; l'écran n'en calcule aucun.
 */
export function QuoteEditor({ quoteId }: { quoteId?: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { currency } = useCompanyLocale();
  const existing = useQuery({
    queryKey: queryKeys.quotes.detail(quoteId ?? "nouveau"),
    queryFn: () =>
      unwrap(api.GET("/api/v1/quotes/{quote_id}", { params: { path: { quote_id: quoteId! } } })),
    enabled: quoteId !== undefined,
  });

  const [mode, setMode] = useState<"existing" | "quick">("quick");
  const [customer, setCustomer] = useState<PickedCustomer | null>(null);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [lines, setLines] = useState<EditLine[]>([]);
  const [validity, setValidity] = useState("30");
  const [note, setNote] = useState("");
  const [globalKind, setGlobalKind] = useState<GlobalKind>("amount");
  const [globalValue, setGlobalValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(quoteId === undefined);
  // « Avec TVA » (ADR 0147) : `null` = la case de la fiche du client, relue par le serveur.
  const [withVat, setWithVat] = useState<boolean | null>(null);
  const { data: me } = useMe();
  const vatMode = me?.company?.tax_mode === "business";
  const pickedCustomer = useQuery({
    queryKey: queryKeys.customers.detail(customer?.id ?? "none"),
    enabled: vatMode && mode === "existing" && Boolean(customer),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/customers/{customer_id}", {
          params: { path: { customer_id: customer!.id } },
        }),
      ),
  });
  const customerVat = mode === "existing" && Boolean(pickedCustomer.data?.vat_liable);
  const vatChecked = withVat ?? customerVat;

  // Le devis chargé remplit le formulaire une fois, pendant le rendu (comme la vente).
  const detail = existing.data;
  if (detail && !loaded) {
    if (detail.customer_id) {
      setMode("existing");
      setCustomer({ id: detail.customer_id, name: detail.customer_name ?? "" });
    } else {
      setMode("quick");
      setName(detail.customer_name ?? "");
      setPhone(detail.customer_phone ?? "");
    }
    setLines(fromDetail(detail));
    setWithVat(detail.with_vat ?? null);
    setValidity(String(detail.validity_days));
    setNote(detail.note ?? "");
    if (detail.global_discount?.rate) {
      setGlobalKind("percent");
      setGlobalValue(rateToPercent(detail.global_discount.rate));
    } else if (detail.global_discount?.amount) {
      setGlobalKind("amount");
      setGlobalValue(detail.global_discount.amount.replace(/\.0+$/, ""));
    }
    setLoaded(true);
  }

  const save = useMutation({
    meta: { toastError: false },
    mutationFn: async (globalDiscount: { amount: string } | { rate: string } | null) => {
      const customerFields =
        mode === "existing" && customer
          ? { customer_id: customer.id }
          : { customer_name: name.trim(), customer_phone: phone.trim() || null };
      const body = {
        ...customerFields,
        validity_days: Number(validity) || 30,
        note: note.trim() || null,
        lines: linesPayload(lines),
        global_discount: globalDiscount,
        ...(vatMode ? { with_vat: vatChecked } : {}),
      };
      if (quoteId) {
        return unwrap(
          api.PATCH("/api/v1/quotes/{quote_id}", {
            params: { path: { quote_id: quoteId } },
            body,
          }),
        );
      }
      return unwrap(api.POST("/api/v1/quotes", { body }));
    },
    onSuccess: async (quote) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.quotes.all });
      router.push(`/sales/quotes/${quote.id}`);
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  const submit = () => {
    setError(null);
    if (lines.length === 0) return setError(t.empty);
    if (mode === "existing" ? !customer : !name.trim()) return setError(t.noCustomer);
    const global = globalDiscountPayload(globalKind, globalValue);
    if (global === "invalid") return setError(t.globalDiscountInvalid);
    if (global === "too_high") return setError(t.globalDiscountTooHigh);
    save.mutate(global);
  };

  if (quoteId && !loaded)
    return <Skeleton className="mx-auto h-96 w-full max-w-page rounded-carte" />;

  const update = (key: string, change: Partial<EditLine>) =>
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...change } : line)),
    );

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <Link
        href={quoteId ? `/sales/quotes/${quoteId}` : "/sales/quotes"}
        className="inline-flex min-h-11 items-center gap-2 self-start font-bold text-ventes hover:text-ventes-encre pointer-coarse:min-h-12"
      >
        <ArrowLeft className="size-[22px]" aria-hidden />
        {labels.quotes.detail.back}
      </Link>
      <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">
        {existing.data ? t.titleEdit(displayNumber(existing.data.quote_no)) : t.titleNew}
      </h1>

      <section className="flex flex-col gap-3 rounded-carte border border-border bg-card p-carte">
        <h2 className="text-lg font-extrabold">{t.customer}</h2>
        <div role="radiogroup" aria-label={t.customer} className="flex gap-2">
          {(["quick", "existing"] as const).map((value) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={mode === value}
              onClick={() => {
                setMode(value);
                setWithVat(null);
              }}
              className={cn(
                "min-h-12 flex-1 rounded-champ border-2 px-3 font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                mode === value
                  ? "border-ventes bg-ventes-teinte text-ventes-encre"
                  : "border-input bg-card",
              )}
            >
              {value === "quick" ? t.quick : t.existing}
            </button>
          ))}
        </div>
        {mode === "existing" ? (
          customer ? (
            <div className="flex items-center justify-between gap-3 rounded-champ bg-muted px-4 py-3">
              <span className="font-bold">{customer.name}</span>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setCustomer(null);
                  setWithVat(null);
                }}
              >
                {t.change}
              </Button>
            </div>
          ) : (
            <CustomerPicker
              currency={currency}
              onSelect={(picked) => picked && setCustomer(picked)}
            />
          )
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1.5 font-bold">
              {t.quickName}
              <input
                value={name}
                maxLength={120}
                autoComplete="off"
                onChange={(event) => setName(event.target.value)}
                className={cn(fieldClasses("ventes"), "min-h-14 px-4 font-normal")}
              />
            </label>
            <label className="flex flex-col gap-1.5 font-bold">
              {t.quickPhone}
              <input
                value={phone}
                type="tel"
                inputMode="tel"
                maxLength={32}
                autoComplete="off"
                onChange={(event) => setPhone(event.target.value)}
                className={cn(fieldClasses("ventes"), "min-h-14 px-4 font-normal numeric")}
              />
            </label>
            <p className="text-muted-foreground sm:col-span-2">{t.quickHint}</p>
          </div>
        )}
        {vatMode && (
          <ToggleSwitch
            label={labels.vat.withVat}
            description={labels.vat.quoteWithVatHint}
            checked={vatChecked}
            onCheckedChange={(value) => setWithVat(value)}
          />
        )}
      </section>

      <section className="flex flex-col gap-3 rounded-carte border border-border bg-card p-carte">
        <h2 className="text-lg font-extrabold">{t.articles}</h2>
        {lines.map((line) => (
          <div
            key={line.key}
            className="flex flex-col gap-2 border-t border-filet pt-3 first:border-t-0"
          >
            <div className="flex items-center gap-3">
              <ProductSquare name={line.name} size="petit" />
              <p className="min-w-0 flex-1 font-bold">{line.name}</p>
              <button
                type="button"
                aria-label={t.remove(line.name)}
                onClick={() => {
                  const index = lines.findIndex((item) => item.key === line.key);
                  setLines((current) => current.filter((item) => item.key !== line.key));
                  showUndo({
                    message: labels.kit.lineRemoved,
                    onUndo: () =>
                      setLines((current) =>
                        current.some((item) => item.key === line.key)
                          ? current
                          : insertAt(current, index, line),
                      ),
                  });
                }}
                className="inline-flex size-12 items-center justify-center rounded-mini text-depenses-encre outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                <Trash2 className="size-5" aria-hidden />
              </button>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <NumberField
                label={t.qty}
                inputMode={quantityInputMode(line.unit)}
                value={line.qty}
                onChange={(qty) => update(line.key, { qty })}
              />
              <NumberField
                label={t.price}
                value={line.price}
                onChange={(price) => update(line.key, { price })}
              />
              <NumberField
                label={t.discount}
                value={line.discount}
                onChange={(discount) => update(line.key, { discount })}
              />
            </div>
          </div>
        ))}
        <ProductAdder
          currency={currency}
          onAdd={(product) =>
            setLines((current) => [
              ...current,
              {
                key: `${product.id}-${current.length}-${Date.now()}`,
                productId: product.id,
                name: product.name,
                unit: product.unit,
                qty: "1",
                price: product.unit_price ?? "",
                discount: "0",
              },
            ])
          }
        />
      </section>

      <section className="flex flex-col gap-3 rounded-carte border border-border bg-card p-carte">
        <h2 id="global-discount-title" className="text-lg font-extrabold">
          {t.globalDiscount}
        </h2>
        <p id="global-discount-hint" className="text-muted-foreground">
          {t.globalDiscountHint}
        </p>
        <div className="flex flex-wrap items-end gap-3">
          <div role="radiogroup" aria-label={t.globalDiscountKind} className="flex gap-2">
            {(["amount", "percent"] as const).map((value) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={globalKind === value}
                onClick={() => setGlobalKind(value)}
                className={cn(
                  "min-h-14 min-w-16 rounded-champ border-2 px-4 text-lg font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                  globalKind === value
                    ? "border-ventes bg-ventes-teinte text-ventes-encre"
                    : "border-input bg-card",
                )}
              >
                {value === "amount" ? t.globalDiscountAmount(currency) : t.globalDiscountPercent}
              </button>
            ))}
          </div>
          <input
            value={globalValue}
            inputMode="decimal"
            autoComplete="off"
            placeholder="0"
            aria-label={t.globalDiscountValue}
            aria-describedby="global-discount-hint"
            onChange={(event) => setGlobalValue(event.target.value)}
            className={cn(
              fieldClasses("ventes"),
              "min-h-14 max-w-48 flex-1 px-4 font-normal numeric placeholder:text-muted-foreground",
            )}
          />
        </div>
      </section>

      <section className="grid gap-3 rounded-carte border border-border bg-card p-carte sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 font-bold">
          {t.validity}
          <input
            value={validity}
            inputMode="numeric"
            onChange={(event) => setValidity(event.target.value.replace(/\D/g, "").slice(0, 3))}
            aria-describedby="validity-hint"
            className={cn(fieldClasses("ventes"), "min-h-14 px-4 font-normal numeric")}
          />
          <span id="validity-hint" className="font-normal text-muted-foreground">
            {t.validityHint}
          </span>
        </label>
        <label className="flex flex-col gap-1.5 font-bold sm:col-span-2">
          {t.note}
          <textarea
            value={note}
            maxLength={1000}
            rows={3}
            onChange={(event) => setNote(event.target.value)}
            className={cn(fieldClasses("ventes"), "px-4 py-3 font-normal")}
          />
        </label>
      </section>

      <FieldError message={error} />
      <Button
        type="button"
        size="lg"
        disabled={save.isPending}
        onClick={submit}
        className="min-h-[60px] bg-ventes text-[19px] font-bold hover:bg-ventes/90"
      >
        {save.isPending && <Loader2 className="size-5 animate-spin" aria-hidden />}
        {save.isPending ? t.saving : t.save}
      </Button>
    </div>
  );
}

function NumberField({
  label,
  value,
  onChange,
  inputMode = "decimal",
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  inputMode?: "numeric" | "decimal";
}) {
  return (
    <label className="flex flex-col gap-1 text-sm font-bold">
      {label}
      <input
        value={value}
        inputMode={inputMode}
        autoComplete="off"
        onChange={(event) => onChange(event.target.value)}
        className={cn(fieldClasses("ventes"), "min-h-12 px-3 text-base font-normal numeric")}
      />
    </label>
  );
}

/** Recherche d'un article du catalogue, ajouté en un toucher (prix du catalogue proposé). */
function ProductAdder({
  currency,
  onAdd,
}: {
  currency: string;
  onAdd: (product: Product) => void;
}) {
  const [text, setText] = useState("");
  const term = useDebouncedValue(text.trim());
  const params = { search: term || undefined, is_active: true, page_size: 8 };
  const products = useQuery({
    queryKey: queryKeys.products.list({ quote: true, ...params }),
    queryFn: () => unwrap(api.GET("/api/v1/products", { params: { query: params } })),
    enabled: term.length > 0,
  });

  return (
    <div className="flex flex-col gap-2 border-t border-filet pt-3">
      <label htmlFor="quote-product-search" className="font-bold">
        {t.addArticle}
      </label>
      <div className="relative">
        <Search
          className="pointer-events-none absolute top-[17px] left-4 size-[22px] text-muted-foreground"
          aria-hidden
        />
        <input
          id="quote-product-search"
          type="search"
          autoComplete="off"
          placeholder={t.searchArticle}
          value={text}
          onChange={(event) => setText(event.target.value)}
          className={cn(fieldClasses("ventes"), "min-h-14 pr-4 pl-12 font-normal")}
        />
      </div>
      {term.length > 0 && (
        <ul className="flex flex-col">
          {(products.data?.items ?? []).map((product) => (
            <li key={product.id}>
              <button
                type="button"
                onClick={() => {
                  onAdd(product);
                  setText("");
                }}
                className="flex min-h-14 w-full items-center gap-3 rounded-mini px-2 text-left outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                <Plus className="size-5 text-ventes" aria-hidden />
                <span className="min-w-0 flex-1 font-bold">{product.name}</span>
                <span className="numeric text-muted-foreground">
                  {formatAmount(product.unit_price, currency)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
