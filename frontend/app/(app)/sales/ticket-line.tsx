"use client";

import { Pencil, X } from "lucide-react";
import { useState } from "react";

import { AmountField, cleanAmount, NumericPad } from "@/components/kit/amount-field";
import { Chip } from "@/components/kit/chip";
import { cleanQuantity } from "@/components/kit/quantity-stepper";
import { fieldClasses, RUBRIQUE_CLASSES } from "@/components/kit/rubrique";
import { FieldError } from "@/components/field-error";
import { ProductHint } from "@/components/products/product-hint";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal, parseDecimalInput, toInputDecimal } from "@/lib/decimal";
import { formatAmount, formatFigure } from "@/lib/format";
import { labels } from "@/lib/labels";
import { quantityInputMode } from "@/lib/units";
import { wholeUnits } from "@/lib/payment-amount";
import { cn } from "@/lib/utils";

import { capText } from "./product-grid";

type Item = Schemas["SaleItemRead"];
export type LineChange = {
  qty?: string;
  discount?: string;
  unit_price?: string;
  price_reason?: string;
};

const t = labels.sales.editor;

const REMOVE = cn(
  "inline-flex min-h-cible min-w-cible items-center justify-center rounded-touche border-2 border-input bg-card font-bold text-danger-ink",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50",
);

const STEP = cn(
  "flex size-12 shrink-0 items-center justify-center rounded-touche border-2 border-input bg-card text-[22px] font-bold text-foreground",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50",
);

/**
 * Une ligne du ticket (maquette 02) : nom et prix unitaire, − quantité +, total de la ligne,
 * puis « Remise » qui ouvre un champ en francs (`discount` de la ligne). La
 * quantité se tape librement ; elle part au serveur quand on quitte le champ. Retirer le
 * dernier article enlève la ligne. Le prix unitaire est un bouton bordé, crayon et
 * « Changer le prix » écrits, à côté de la remise (ADR 0107) : montant libre, motif
 * facultatif, « Revenir au prix habituel ». Un prix changé garde l'habituel barré dessous.
 */
export function TicketLine({
  item,
  hint,
  currency,
  error,
  disabled,
  left = null,
  unit = "",
  onChange,
  onRemove,
}: {
  item: Item;
  /** Description, ou référence d'un homonyme du panier (ADR 0108). */
  hint?: string;
  currency: string;
  error?: string;
  /** Stock vendable d'un article suivi, `null` sans limite (ADR 0109). */
  left?: string | null;
  unit?: string;
  disabled: boolean;
  onChange: (change: LineChange) => void;
  onRemove: () => void;
}) {
  const name = item.product_name ?? labels.sales.deletedProduct;
  const discountValue = wholeUnits(item.discount).toString();
  const [qty, setQty] = useState(toInputDecimal(item.qty));
  const [discount, setDiscount] = useState(discountValue === "0" ? "" : discountValue);
  const [discountOpen, setDiscountOpen] = useState(discountValue !== "0");
  const [priceOpen, setPriceOpen] = useState(false);
  // Le serveur fait foi : sa réponse remplace ce qui a été tapé (état dérivé, recalé au
  // rendu plutôt que dans un effet).
  const [synced, setSynced] = useState({ qty: item.qty, discount: discountValue });
  if (synced.qty !== item.qty || synced.discount !== discountValue) {
    setSynced({ qty: item.qty, discount: discountValue });
    setQty(toInputDecimal(item.qty));
    setDiscount(discountValue === "0" ? "" : discountValue);
  }

  const commitQty = (raw: string) => {
    const parsed = parseDecimalInput(raw);
    if (parsed === null || compareDecimal(parsed, "0") !== 1) {
      if (parsed !== null) onRemove();
      else setQty(toInputDecimal(item.qty));
      return;
    }
    if (compareDecimal(parsed, item.qty) !== 0) onChange({ qty: parsed });
  };
  const capped = left !== null && compareDecimal(item.qty, left) !== -1;
  const step = (delta: 1 | -1) => {
    const current = parseDecimalInput(qty) ?? item.qty;
    const whole = wholeUnits(current) + BigInt(delta);
    if (whole <= 0n) onRemove();
    else onChange({ qty: whole.toString() });
  };
  const commitDiscount = () => {
    const value = discount || "0";
    if (value !== discountValue) onChange({ discount: value });
  };

  return (
    <div className="border-t border-filet">
      <div className="flex items-center gap-2.5 pt-3 pb-1">
        <div className="min-w-0 flex-1">
          <div className="font-bold">{name}</div>
          <ProductHint text={hint} name={name} expandable />
        </div>
        <button
          type="button"
          className={STEP}
          disabled={disabled}
          onClick={() => step(-1)}
          aria-label={t.decrease(name)}
        >
          <span aria-hidden>−</span>
        </button>
        <input
          inputMode={quantityInputMode(unit || item.product_unit)}
          autoComplete="off"
          aria-label={labels.sales.qtyLabel(name)}
          aria-invalid={error ? true : undefined}
          value={qty}
          disabled={disabled}
          onChange={(event) => setQty(cleanQuantity(event.target.value))}
          onBlur={(event) => commitQty(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") commitQty(event.currentTarget.value);
          }}
          className={cn(
            fieldClasses("ventes"),
            "h-12 w-14 rounded-mini text-center text-[19px] font-extrabold numeric",
          )}
        />
        <button
          type="button"
          className={STEP}
          disabled={disabled || capped}
          onClick={() => step(1)}
          aria-label={t.increase(name)}
        >
          <span aria-hidden>+</span>
        </button>
        <div className="w-[92px] text-right font-extrabold numeric">
          {formatFigure(item.line_total, currency)}
        </div>
      </div>
      {priceOpen && (
        <PriceEditor
          key={item.unit_price}
          item={item}
          name={name}
          currency={currency}
          disabled={disabled}
          onApply={(change) => {
            onChange(change);
            setPriceOpen(false);
          }}
        />
      )}
      <div className="flex flex-wrap items-center gap-2.5 pb-2.5">
        <button
          type="button"
          onClick={() => setPriceOpen((open) => !open)}
          aria-expanded={priceOpen}
          aria-label={t.priceAria(name, formatAmount(item.unit_price, currency))}
          disabled={disabled}
          className={cn(
            "inline-flex min-h-cible items-center gap-2 rounded-touche border-2 px-3 text-left font-semibold numeric",
            "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50",
            item.price_changed ? RUBRIQUE_CLASSES.ventes.picked : "border-input bg-card",
          )}
        >
          <Pencil className="size-5 shrink-0 text-ventes-encre" strokeWidth={2.5} aria-hidden />
          <span>{t.unitPrice(formatAmount(item.unit_price, currency))}</span>
          <span className="font-bold text-ventes-encre">{t.priceButton}</span>
        </button>
        <button
          type="button"
          onClick={() => setDiscountOpen((open) => !open)}
          aria-expanded={discountOpen}
          className="min-h-12 px-1 font-bold text-ventes-encre outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {discountValue !== "0"
            ? t.discountSet(formatAmount(item.discount, currency))
            : t.discountOpen}
        </button>
        {discountOpen && (
          <label className="flex items-center gap-2 font-semibold">
            {t.discount}
            <input
              inputMode="numeric"
              autoComplete="off"
              aria-label={t.discountAria(name)}
              value={discount}
              disabled={disabled}
              onChange={(event) => setDiscount(cleanAmount(event.target.value))}
              onBlur={commitDiscount}
              onKeyDown={(event) => {
                if (event.key === "Enter") commitDiscount();
              }}
              className={cn(
                fieldClasses("ventes"),
                "h-12 w-[110px] rounded-mini text-center text-[19px] font-extrabold numeric",
              )}
            />
            {labels.kit.currencyShort}
          </label>
        )}
        {/* La ligne entière d'un geste, quelle que soit sa quantité (ADR 0150). Au bout de
            la rangée du prix : la première rangée est pleine à 360 px. */}
        <button
          type="button"
          className={cn(REMOVE, "ml-auto")}
          disabled={disabled}
          onClick={onRemove}
          aria-label={t.removeLine(name)}
          title={t.removeLine(name)}
        >
          <X className="size-5" strokeWidth={2.5} aria-hidden />
        </button>
      </div>
      {capped && !error && (
        <p className="pb-2 text-sm font-bold text-stock-encre">{capText(left, unit)}</p>
      )}
      {item.price_changed && (
        <p className="pb-2.5 text-sm">
          <span className="font-bold text-ventes-encre">{t.priceChanged}</span>
          {" · "}
          {t.usualBefore}{" "}
          <s className="numeric">{formatAmount(item.list_price ?? "0", currency)}</s>
          {item.price_reason ? ` · ${item.price_reason}` : null}
        </p>
      )}
      <FieldError message={error} />
    </div>
  );
}

/**
 * Changement du prix d'une ligne (ADR 0107) : le montant se tape ou se compose au pavé,
 * le prix habituel est rappelé, un motif est proposé sans être demandé. À 0 (cadeau), il
 * faut confirmer une seconde fois.
 */
function PriceEditor({
  item,
  name,
  currency,
  disabled,
  onApply,
}: {
  item: Item;
  name: string;
  currency: string;
  disabled: boolean;
  onApply: (change: LineChange) => void;
}) {
  const usual = item.list_price ?? item.unit_price;
  const [price, setPrice] = useState(wholeUnits(item.unit_price).toString());
  const [reason, setReason] = useState(item.price_reason ?? "");
  const [giftAsked, setGiftAsked] = useState(false);
  const isGift = price === "0";

  const apply = () => {
    if (price === "") return;
    if (isGift && !giftAsked) {
      setGiftAsked(true);
      return;
    }
    onApply({ unit_price: price, price_reason: reason.trim() });
  };

  return (
    <div
      className="space-y-3 rounded-carte bg-voile p-3"
      role="group"
      aria-label={t.priceTitle(name)}
    >
      <AmountField
        label={t.priceLabel}
        value={price}
        onChange={(value) => {
          setPrice(value);
          setGiftAsked(false);
        }}
        hint={t.usualPrice(formatAmount(usual, currency))}
      />
      <NumericPad
        value={price}
        onChange={(value) => {
          setPrice(value);
          setGiftAsked(false);
        }}
      />
      <div className="space-y-2">
        <div className="text-libelle">{t.priceReason}</div>
        <div className="flex flex-wrap gap-2">
          {t.priceReasons.map((choice) => (
            <Chip
              key={choice}
              selected={reason === choice}
              onClick={() => setReason(reason === choice ? "" : choice)}
            >
              {choice}
            </Chip>
          ))}
        </div>
        <input
          aria-label={t.priceReasonFree}
          placeholder={t.priceReasonFree}
          autoComplete="off"
          maxLength={120}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          className={cn(fieldClasses("ventes"), "min-h-cible rounded-mini px-3")}
        />
      </div>
      {giftAsked && (
        <p role="alert" className="font-bold text-ventes-encre">
          {t.giftConfirm(name)}
        </p>
      )}
      <div className="flex flex-wrap gap-2.5">
        <button
          type="button"
          onClick={apply}
          disabled={disabled || price === ""}
          className={cn(
            RUBRIQUE_CLASSES.ventes.solid,
            "min-h-cible rounded-touche px-5 font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50",
          )}
        >
          {giftAsked ? t.giftApply : t.priceApply}
        </button>
        {item.price_changed && (
          <button
            type="button"
            onClick={() => onApply({ unit_price: usual })}
            disabled={disabled}
            className="min-h-cible rounded-touche border-2 border-input bg-card px-5 font-bold text-foreground outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {t.priceReset(formatAmount(usual, currency))}
          </button>
        )}
      </div>
    </div>
  );
}
