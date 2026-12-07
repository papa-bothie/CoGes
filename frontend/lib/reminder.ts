import { formatAmount } from "@/lib/format";
import { firstName } from "@/lib/people";
import { displayNumber } from "@/lib/units";

/** Une facture non soldée, telle que la rend `GET …/open-invoices` (ADR 0140). */
export interface ReminderInvoice {
  sale_no: string | null;
  balance: string;
  overdue_days: number | null;
}

/** « a », « a et b », « a, b et c ». */
function listInWords(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} et ${items[items.length - 1]}`;
}

function invoiceInWords(invoice: ReminderInvoice, currency: string): string {
  const amount = formatAmount(invoice.balance, currency);
  const late = invoice.overdue_days
    ? `, en retard de ${invoice.overdue_days} jour${invoice.overdue_days > 1 ? "s" : ""}`
    : "";
  const what = invoice.sale_no ? `facture n° ${displayNumber(invoice.sale_no)}` : "une dette";
  return `${what} (${amount}${late})`;
}

/**
 * Le message de relance WhatsApp (prompt 47, bloc A ; ADR 0143), en mots simples :
 * « Bonjour Moussa, il reste 43 000 F à régler chez Boutique Keur Fatou : facture n° 42
 * (25 000 F, en retard de 12 jours) et facture n° 57 (18 000 F). Merci. »
 * Les montants et les retards viennent du serveur ; aucun lien vers CoGes.
 */
export function reminderMessage({
  customer,
  shop,
  total,
  invoices,
  currency,
}: {
  customer: string;
  shop: string;
  total: string;
  invoices: ReminderInvoice[];
  currency: string;
}): string {
  const head = `Bonjour ${firstName(customer)}, il reste ${formatAmount(total, currency)} à régler chez ${shop}`;
  if (invoices.length === 0) return `${head}. Merci.`;
  const details = listInWords(invoices.map((invoice) => invoiceInWords(invoice, currency)));
  return `${head} : ${details}. Merci.`;
}
