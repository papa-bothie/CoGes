"use client";

import { Plus, X } from "lucide-react";
import { useId } from "react";

import type { Schemas } from "@/lib/api/schema";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { nextMethod, SPLIT_METHODS, type SplitCheck, type SplitLine } from "@/lib/payment-split";
import { cn } from "@/lib/utils";

import { AmountField } from "./amount-field";
import { PaymentMethodIcon } from "./payment-method-icon";
import type { Rubrique } from "./rubrique";

type Method = Schemas["PaymentMethod"];
const t = labels.payment.split;

/**
 * Paiement mixte (prompt 47, bloc M ; ADR 0141) : une ligne moyen + montant par part,
 * quatre au plus, chaque moyen une fois ; « Ajouter un moyen » ; le reste en direct.
 * Partagé par la vente, « Encaisser » et « Payer un fournisseur ».
 */
export function PaymentSplit({
  lines,
  onChange,
  check,
  restText,
  errorText,
  currency,
  rubrique = "ventes",
}: {
  lines: readonly SplitLine[];
  onChange: (lines: SplitLine[]) => void;
  check: SplitCheck;
  /** « Reste 2 500 F : il deviendra une dette », ou « Reste 2 500 F à répartir ». */
  restText: (rest: string) => string;
  /** Le message d'une erreur de saisie, déjà en mots. */
  errorText: string | null;
  currency: string;
  rubrique?: Rubrique;
}) {
  const titleId = useId();
  const next = nextMethod(lines);
  const update = (index: number, change: Partial<SplitLine>) =>
    onChange(lines.map((line, at) => (at === index ? { ...line, ...change } : line)));
  return (
    <fieldset aria-labelledby={titleId} className="flex flex-col gap-3">
      <legend id={titleId} className="mb-1 text-libelle">
        {t.title}
      </legend>
      {lines.map((line, index) => {
        const name = labels.paymentMethods[line.method];
        return (
          <div key={`${line.method}-${index}`} className="flex flex-wrap items-end gap-2">
            <label className="flex min-w-[150px] flex-[1_1_150px] flex-col gap-1">
              <span className="text-sm font-semibold text-muted-foreground">
                {t.method(index + 1)}
              </span>
              <span className="relative flex items-center">
                <PaymentMethodIcon
                  method={line.method}
                  size={28}
                  className="pointer-events-none absolute left-3"
                />
                <select
                  value={line.method}
                  onChange={(event) => update(index, { method: event.target.value as Method })}
                  className={cn(
                    "h-14 w-full rounded-champ border-2 border-input bg-card pr-3 pl-12 text-lg font-semibold",
                    "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                  )}
                >
                  {SPLIT_METHODS.filter(
                    (method) =>
                      method === line.method || !lines.some((other) => other.method === method),
                  ).map((method) => (
                    <option key={method} value={method}>
                      {labels.paymentMethods[method]}
                    </option>
                  ))}
                </select>
              </span>
            </label>
            <div className="min-w-[150px] flex-[1_1_150px]">
              <AmountField
                label={t.amount(name)}
                hideLabel
                size="rendu"
                rubrique={rubrique}
                value={line.amount}
                onChange={(amount) => update(index, { amount })}
              />
            </div>
            {lines.length > 1 && (
              <button
                type="button"
                aria-label={t.remove(name)}
                onClick={() => onChange(lines.filter((_, at) => at !== index))}
                className={cn(
                  "flex size-14 shrink-0 items-center justify-center rounded-champ border-2 border-input bg-card",
                  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
                )}
              >
                <X className="size-5" aria-hidden />
              </button>
            )}
          </div>
        );
      })}
      {next && (
        <button
          type="button"
          onClick={() => onChange([...lines, { method: next, amount: "" }])}
          className={cn(
            "flex min-h-12 items-center justify-center gap-2 self-start rounded-full border-2 border-input bg-card px-5 font-semibold",
            "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
          )}
        >
          <Plus className="size-5" aria-hidden />
          {t.add}
        </button>
      )}
      <p role="status" className="font-bold numeric">
        {check.rest > 0n ? restText(formatAmount(check.rest.toString(), currency)) : t.covered}
      </p>
      {errorText && <p className="text-sm font-semibold text-danger-ink">{errorText}</p>}
    </fieldset>
  );
}
