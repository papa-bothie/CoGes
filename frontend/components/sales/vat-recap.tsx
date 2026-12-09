import { formatAmount } from "@/lib/format/money";
import { cn } from "@/lib/utils";
import { type TaxLine, vatRecap } from "@/lib/vat";

/**
 * Récapitulatif d'une vente ou d'un devis « Avec TVA » (ADR 0147) : Total HT, une ligne par
 * taux, Total TTC. Rien hors de ce cas. Les montants viennent du serveur, jamais recalculés.
 */
export function VatRecap({
  sale,
  currency,
  className,
}: {
  sale: { with_vat?: boolean | null; total: string; tax_total: string; tax_breakdown?: TaxLine[] };
  currency: string;
  className?: string;
}) {
  const rows = vatRecap(sale);
  if (!rows) return null;
  return (
    <dl className={cn("grid gap-1", className)} data-testid="vat-recap">
      {rows.map((row) => (
        <div key={row.key} className="flex items-baseline justify-between gap-3">
          <dt className={cn(row.strong && "font-bold")}>{row.label}</dt>
          <dd className={cn("numeric", row.strong && "font-bold")}>
            {formatAmount(row.amount, currency)}
          </dd>
        </div>
      ))}
    </dl>
  );
}
