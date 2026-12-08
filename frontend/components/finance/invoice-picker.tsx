"use client";

import { formatAmount, formatDate, formatDayMonth } from "@/lib/format";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

/** Les mots du sélecteur : factures d'un client ou livraisons d'un fournisseur. */
export type PickerCopy = {
  title: string;
  check: (what: string) => string;
  line: (date: string, total: string) => string;
  paidAlready: (amount: string) => string;
  rest: string;
  late: (days: number) => string;
  dueOn: (day: string) => string;
  noDue: string;
  gets: (amount: string) => string;
  notNow: string;
  settled: string;
  lineAmount: (what: string) => string;
};

/** Une facture non soldée telle qu'« Encaisser » la montre (ADR 0140), ou une livraison
 * qu'« Payer » propose (ADR 0144). */
export type InvoiceRow = {
  id: string;
  /** « Facture n° 42 », ou « Dette saisie à la main ». */
  title: string;
  /** Les articles de la vente, en mots courts (« Riz, huile, sucre »). */
  names?: string | null;
  invoiceDate: string;
  principal: string;
  amountPaid: string;
  balance: string;
  dueDate: string | null;
  overdueDays: number | null;
  /** Soldée par le règlement qui vient d'être fait : montrée « Payé », sans case. */
  settled?: boolean;
};

/**
 * Factures à cocher sous le client choisi (prompt 47, bloc S). Le retard s'écrit en mots
 * ET en couleur (jamais la couleur seule) ; chaque ligne cochée dit ce qu'elle reçoit,
 * ou porte son champ en mode « Ajuster ».
 */
export function InvoicePicker({
  rows,
  checked,
  onToggle,
  shares,
  adjusted,
  onAdjust,
  badLine,
  currency,
  timeZone,
  copy = labels.moneyScreens.collect.invoices,
}: {
  rows: readonly InvoiceRow[];
  checked: readonly string[];
  onToggle: (id: string) => void;
  /** Ce que reçoit chaque facture ; vide tant qu'aucun montant n'est tapé. */
  shares: Record<string, bigint>;
  adjusted: Record<string, string> | null;
  onAdjust: (id: string, value: string) => void;
  badLine: string | null;
  currency: string;
  timeZone: string;
  copy?: PickerCopy;
}) {
  const t = copy;
  return (
    <ul aria-label={t.title} className="flex flex-col">
      {rows.map((row) => {
        const isChecked = !row.settled && checked.includes(row.id);
        const share = shares[row.id];
        const inputId = `invoice-${row.id}`;
        return (
          <li
            key={row.id}
            className={cn("flex flex-wrap items-start gap-x-3 gap-y-2 border-b border-filet py-3")}
          >
            {row.settled ? (
              <span aria-hidden className="size-6 shrink-0" />
            ) : (
              <input
                id={inputId}
                type="checkbox"
                checked={isChecked}
                onChange={() => onToggle(row.id)}
                aria-label={t.check(row.title)}
                className="mt-0.5 size-6 shrink-0 cursor-pointer accent-[var(--primary)]"
              />
            )}
            <label htmlFor={row.settled ? undefined : inputId} className="min-w-0 flex-[1_1_220px]">
              <span className="block font-bold">{row.title}</span>
              {row.names ? (
                <span className="block truncate text-muted-foreground">{row.names}</span>
              ) : null}
              <span className="block numeric text-muted-foreground">
                {t.line(
                  formatDate(row.invoiceDate, timeZone),
                  formatAmount(row.principal, currency),
                )}
                {Number(row.amountPaid) > 0
                  ? ` · ${t.paidAlready(formatAmount(row.amountPaid, currency))}`
                  : null}
              </span>
              {row.settled ? null : row.overdueDays ? (
                <span className="mt-1 inline-block rounded-full bg-depenses-teinte px-2.5 py-0.5 text-sm font-bold text-depenses-encre">
                  {t.late(row.overdueDays)}
                </span>
              ) : (
                <span className="block text-sm text-muted-foreground">
                  {row.dueDate ? t.dueOn(formatDayMonth(row.dueDate)) : t.noDue}
                </span>
              )}
            </label>
            <div className="ml-auto flex flex-col items-end gap-1 text-right">
              {row.settled ? (
                <span className="inline-flex min-w-[120px] items-center justify-center rounded-full bg-ventes-teinte px-3 py-1.5 text-sm font-bold text-ventes-encre">
                  {t.settled}
                </span>
              ) : (
                <>
                  <span className="numeric">
                    <span className="text-muted-foreground">{t.rest} </span>
                    <strong className="font-extrabold">
                      {formatAmount(row.balance, currency)}
                    </strong>
                  </span>
                  {isChecked && adjusted ? (
                    <input
                      inputMode="numeric"
                      autoComplete="off"
                      aria-label={t.lineAmount(row.title)}
                      aria-invalid={badLine === row.id || undefined}
                      value={adjusted[row.id] ?? ""}
                      onChange={(event) => onAdjust(row.id, event.target.value.replace(/\D/g, ""))}
                      className={cn(
                        "h-12 w-36 rounded-champ border-2 border-border bg-background px-3 text-right text-lg font-bold numeric",
                        "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                        badLine === row.id && "border-depenses-encre",
                      )}
                    />
                  ) : !isChecked ? (
                    <span className="text-sm text-muted-foreground">{t.notNow}</span>
                  ) : share !== undefined ? (
                    <span className="text-sm font-bold numeric text-ventes-encre">
                      {t.gets(formatAmount(share.toString(), currency))}
                    </span>
                  ) : null}
                </>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
