"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { pdfFromResponse } from "@/lib/pdf-share";
import { displayNumber } from "@/lib/units";
import { whatsappLink } from "@/lib/whatsapp";

import { type SettlementDoc, SettlementDocumentPage } from "../../settlement-document";

const t = labels.receipt.settlement;

/** Le reçu tel que le gabarit commun le lit. */
export function receiptDoc(data: Schemas["SettlementReceipt"]): SettlementDoc {
  return {
    company: data.company,
    number: data.receipt_no,
    title: t.title(displayNumber(data.receipt_no)),
    at: data.received_at,
    cancelled: data.cancelled,
    words: { ...t, party: t.customer },
    party: { name: data.customer.name, phone: data.customer.phone ?? null },
    by: data.received_by ?? null,
    lines: data.lines.map((line) => ({
      key: line.debt_id,
      title: line.sale_no ? t.invoice(displayNumber(line.sale_no)) : t.manualDebt,
      detail: null,
      day: line.invoice_date ?? null,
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
 * Reçu de règlement (prompt 47, bloc R ; ADR 0142) : chaque facture réglée (montant, déjà
 * payé, payé ce jour, reste), les moyens, le montant reçu et ce que le client doit encore.
 * Montants figés par le serveur. Petit ticket ou A4 au choix (Réglages par défaut,
 * `?format=`), impression et PDF au format montré.
 */
export function SettlementReceiptView({ settlementId }: { settlementId: string }) {
  const receipt = useQuery({
    queryKey: queryKeys.settlements.receipt(settlementId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/settlements/{settlement_id}/receipt", {
          params: { path: { settlement_id: settlementId } },
        }),
      ),
  });
  const data = receipt.data;
  const currency = data?.company.currency ?? "XOF";
  const shareText = data
    ? t.share(
        data.company.name,
        displayNumber(data.receipt_no),
        formatAmount(data.amount, currency),
        formatAmount(data.balance_after, currency),
      )
    : undefined;

  return (
    <SettlementDocumentPage
      doc={data ? receiptDoc(data) : undefined}
      error={receipt.error}
      onRetry={() => void receipt.refetch()}
      back={data ? { href: `/customers/${data.customer.id}`, label: t.back } : null}
      accent={{
        button: "bg-clients text-primary-foreground hover:bg-clients/90",
        pressed: "border-clients bg-clients",
      }}
      loadPdf={async (format) =>
        pdfFromResponse(
          await api.GET("/api/v1/settlements/{settlement_id}/receipt/pdf", {
            params: { path: { settlement_id: settlementId }, query: { format } },
            parseAs: "blob",
          }),
          `Recu-${data?.receipt_no ?? settlementId}.pdf`,
        )
      }
      shareText={shareText}
      fallback={shareText && data ? whatsappLink(shareText, data.customer.phone) : undefined}
    />
  );
}
