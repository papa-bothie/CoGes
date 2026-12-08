"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { pdfFromResponse } from "@/lib/pdf-share";
import { displayNumber } from "@/lib/units";

import { type SettlementDoc, SettlementDocumentPage } from "../../settlement-document";

const p = labels.receipt.supplierPayment;

/** La pièce telle que le gabarit commun la lit. */
export function slipDoc(data: Schemas["SupplierPaymentSlip"]): SettlementDoc {
  return {
    company: data.company,
    number: data.payment_no,
    title: p.title(displayNumber(data.payment_no)),
    at: data.paid_at,
    cancelled: data.cancelled,
    words: { ...p, party: p.supplier },
    party: { name: data.supplier.name, phone: data.supplier.phone ?? null },
    by: data.paid_by ?? null,
    lines: data.lines.map((line) => ({
      key: line.debt_id,
      title: line.product_names.length ? p.delivery : p.manualDebt,
      detail: line.product_names.length ? line.product_names.join(", ") : null,
      day: line.delivered_at ?? null,
      principal: line.principal,
      paidBefore: line.paid_before,
      paidNow: line.paid_now,
      balanceAfter: line.balance_after,
    })),
    parts: data.parts,
    amount: data.amount,
    balanceAfter: data.balance_after,
  };
}

/**
 * Pièce de paiement fournisseur `PF-…` (prompt 47, bloc E ; ADR 0144), document interne au
 * gabarit du reçu d'un client (ADR 0142) : chaque livraison réglée, les moyens, le montant
 * payé et ce que la boutique lui doit encore. Petit ticket ou A4 au choix, impression et
 * PDF au format montré. Pas de partage WhatsApp vers le fournisseur.
 */
export function SupplierPaymentSlipView({ settlementId }: { settlementId: string }) {
  const slip = useQuery({
    queryKey: queryKeys.settlements.paymentSlip(settlementId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/settlements/{settlement_id}/payment-slip", {
          params: { path: { settlement_id: settlementId } },
        }),
      ),
  });
  const data = slip.data;
  return (
    <SettlementDocumentPage
      doc={data ? slipDoc(data) : undefined}
      error={slip.error}
      onRetry={() => void slip.refetch()}
      back={data ? { href: `/suppliers/${data.supplier.id}`, label: p.back } : null}
      accent={{
        button: "bg-argent text-primary-foreground hover:bg-argent/90",
        pressed: "border-argent bg-argent",
      }}
      loadPdf={async (format) =>
        pdfFromResponse(
          await api.GET("/api/v1/settlements/{settlement_id}/payment-slip/pdf", {
            params: { path: { settlement_id: settlementId }, query: { format } },
            parseAs: "blob",
          }),
          `Paiement-${data?.payment_no ?? settlementId}.pdf`,
        )
      }
    />
  );
}
