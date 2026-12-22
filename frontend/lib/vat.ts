/**
 * TVA par client entreprise (ADR 0147). Le serveur calcule tout ; l'écran ne fait que
 * nommer les lignes du récapitulatif qu'il reçoit (`tax_breakdown`, `with_vat`).
 */
import { compareDecimal, rateToPercent } from "@/lib/decimal";

export type TaxMode = "none" | "all" | "business";
export const TAX_MODES: readonly TaxMode[] = ["none", "all", "business"];

/** Mode de la boutique ; sans `tax_mode`, l'interrupteur d'avant (absent = activé). */
export function taxModeOf(settings: Record<string, unknown>): TaxMode {
  const mode = settings.tax_mode;
  if (mode === "none" || mode === "all" || mode === "business") return mode;
  return settings.tax_enabled === false ? "none" : "all";
}

export type TaxLine = { rate: string; base: string; tax: string };
export type RecapRow = { key: string; label: string; amount: string; strong?: boolean };

/** « TVA (18 %) », avec une espace insécable avant le signe. */
export function vatLabel(rate: string): string {
  return `TVA (${rateToPercent(rate)} %)`;
}

/** Soustraction exacte de deux montants décimaux de l'API (« 10000.00 »), sans float. */
export function minus(a: string, b: string): string {
  const cents = (value: string) => {
    const [whole = "0", fraction = ""] = value.split(".");
    const sign = whole.startsWith("-") ? -1n : 1n;
    return (
      sign * (BigInt(whole.replace("-", "")) * 100n + BigInt(fraction.padEnd(2, "0").slice(0, 2)))
    );
  };
  const diff = cents(a) - cents(b);
  const abs = diff < 0n ? -diff : diff;
  return `${diff < 0n ? "-" : ""}${abs / 100n}.${(abs % 100n).toString().padStart(2, "0")}`;
}

/**
 * Récapitulatif d'une vente (ou d'un devis) « Avec TVA » : Total HT, une ligne par taux,
 * Total TTC. `null` hors de ce cas : l'écran garde son seul « Total ».
 */
export function vatRecap(sale: {
  with_vat?: boolean | null;
  total: string;
  tax_total: string;
  tax_breakdown?: TaxLine[];
}): RecapRow[] | null {
  if (!sale.with_vat) return null;
  return [
    { key: "ht", label: "Total HT", amount: minus(sale.total, sale.tax_total) },
    ...(sale.tax_breakdown ?? []).map((line) => ({
      key: `tva-${line.rate}`,
      label: vatLabel(line.rate),
      amount: line.tax,
    })),
    { key: "ttc", label: "Total TTC", amount: sale.total, strong: true },
  ];
}

/** « NINEA 0012345 2G3 », « RC SN-DKR-… » : les numéros d'un client entreprise. */
export function customerNumbers(
  customer?: {
    ninea?: string | null;
    trade_register?: string | null;
  } | null,
): string[] {
  if (!customer) return [];
  return [
    ...(customer.ninea ? [`NINEA ${customer.ninea}`] : []),
    ...(customer.trade_register ? [`RC ${customer.trade_register}`] : []),
  ];
}

/**
 * Le bas d'un ticket ou d'une facture, toujours dans cet ordre (ADR 0151), comme le PDF
 * du serveur (`sales.documents.total_rows`) : « Sous-total » (hors taxe, avant remise),
 * « Remise » s'il y en a une, « Total HT » pour une vente « Avec TVA », puis la TVA :
 * « TVA » à 0 F quand il n'y en a pas, sinon une ligne par taux. Le total suit, à part.
 */
export function totalRows(sale: {
  subtotal: string;
  discount_total: string;
  tax_total: string;
  with_vat?: boolean | null;
  tax_breakdown?: TaxLine[];
}): RecapRow[] {
  const positive = (value: string) => compareDecimal(value, "0") === 1;
  const rows: RecapRow[] = [{ key: "subtotal", label: "Sous-total", amount: sale.subtotal }];
  if (positive(sale.discount_total)) {
    rows.push({ key: "discount", label: "Remise", amount: `-${sale.discount_total}` });
  }
  if (sale.with_vat) {
    rows.push({ key: "ht", label: "Total HT", amount: minus(sale.subtotal, sale.discount_total) });
  }
  const breakdown = sale.tax_breakdown ?? [];
  if (!positive(sale.tax_total)) rows.push({ key: "tva", label: "TVA", amount: "0.00" });
  else if (breakdown.length > 0) {
    rows.push(
      ...breakdown.map((line) => ({
        key: `tva-${line.rate}`,
        label: vatLabel(line.rate),
        amount: line.tax,
      })),
    );
  } else rows.push({ key: "tva", label: "TVA", amount: sale.tax_total });
  return rows;
}
