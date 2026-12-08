"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { useMe } from "@/hooks/use-me";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

/** Format d'une pièce imprimée : petit ticket 80 mm ou feuille A4. */
export type ReceiptFormat = "ticket" | "a4";

const t = labels.receipt;

/**
 * Impression : la feuille A4 numérote ses pages (« Page 1/2 ») dans la marge basse —
 * Chrome et Edge ; le PDF du serveur le fait partout (bloc T). Le ticket suit la bande.
 * Communs au reçu d'une vente, au reçu de règlement et à la pièce de paiement fournisseur.
 */
export const A4_PAGE = `@media print { @page { size: A4; margin: 12mm 12mm 16mm;
  @bottom-right { content: "${t.page} " counter(page) "/" counter(pages);
  font: 10px sans-serif; } } }`;
export const TICKET_PAGE = "@media print { @page { size: 80mm auto; margin: 4mm; } }";

/** Le style `@page` du format choisi. */
export function printPage(format: ReceiptFormat): string {
  return format === "a4" ? A4_PAGE : TICKET_PAGE;
}

/**
 * Le format montré : celui de l'adresse (`?format=`), sinon celui des Réglages
 * (« Ma boutique », ADR 0075). Le choix réécrit l'adresse sans recharger la page ; le
 * format des Réglages n'y figure pas.
 */
export function useReceiptFormat(): {
  format: ReceiptFormat;
  setFormat: (next: ReceiptFormat) => void;
} {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { data: me } = useMe();
  const fallback: ReceiptFormat = me?.company.receipt_format ?? "ticket";
  const requested = params.get("format");
  const format: ReceiptFormat = requested === "a4" || requested === "ticket" ? requested : fallback;
  const setFormat = (next: ReceiptFormat) =>
    router.replace(next === fallback ? pathname : `${pathname}?format=${next}`, { scroll: false });
  return { format, setFormat };
}

/** Le groupe « Petit ticket / A4 » (boutons à `aria-pressed`), couleur de la rubrique. */
export function FormatChoice({
  format,
  onChange,
  a4Label = t.a4,
  active = "border-ventes bg-ventes",
}: {
  format: ReceiptFormat;
  onChange: (next: ReceiptFormat) => void;
  a4Label?: string;
  active?: string;
}) {
  return (
    <div role="group" aria-label={t.format} className="flex flex-wrap gap-2">
      {(["ticket", "a4"] as const).map((value) => (
        <button
          key={value}
          type="button"
          aria-pressed={format === value}
          onClick={() => onChange(value)}
          className={cn(
            "min-h-bouton rounded-champ border-2 px-5 text-[17px] font-bold",
            "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
            format === value
              ? cn(active, "text-primary-foreground")
              : "border-input bg-card text-foreground hover:bg-voile",
          )}
        >
          {value === "ticket" ? t.ticket : a4Label}
        </button>
      ))}
    </div>
  );
}
