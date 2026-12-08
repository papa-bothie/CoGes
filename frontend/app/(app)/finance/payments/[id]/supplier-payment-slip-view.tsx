"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Printer } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { ErrorState } from "@/components/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { formatAmount, formatDate, formatDateTime, formatFigure } from "@/lib/format";
import { labels } from "@/lib/labels";
import { pdfFromResponse } from "@/lib/pdf-share";
import { displayNumber } from "@/lib/units";
import { cn } from "@/lib/utils";

import { PdfActions } from "../../../sales/pdf-actions";
import { TicketHeader } from "../../../sales/receipt-parts";

const t = labels.receipt.settlement;
const p = labels.receipt.supplierPayment;

const BUTTON = cn(
  "inline-flex min-h-bouton items-center justify-center gap-2.5 rounded-bouton px-5 text-[17px] font-bold",
  "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
);
const SECONDARY = cn(BUTTON, "border-2 border-input bg-card text-foreground hover:bg-voile");

function Row({
  left,
  right,
  className,
}: {
  left: ReactNode;
  right: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex justify-between gap-2", className)}>
      <span>{left}</span>
      <span>{right}</span>
    </div>
  );
}

/**
 * Pièce de paiement fournisseur `PF-…` (prompt 47, bloc E ; ADR 0144), document interne au
 * gabarit du reçu d'un client (ADR 0142) : chaque livraison réglée (montant, déjà payé,
 * payé ce jour, reste), les moyens, le montant payé et ce que la boutique lui doit encore.
 * Montants figés par le serveur ; le PDF suit le format choisi dans Réglages. Pas de
 * partage WhatsApp vers le fournisseur.
 */
export function SupplierPaymentSlipView({ settlementId }: { settlementId: string }) {
  const { timeZone } = useCompanyLocale();
  const { data: me } = useMe();
  const receipt = useQuery({
    queryKey: queryKeys.settlements.paymentSlip(settlementId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/settlements/{settlement_id}/payment-slip", {
          params: { path: { settlement_id: settlementId } },
        }),
      ),
  });
  const data = receipt.data;
  const currency = data?.company.currency ?? "XOF";
  const format = me?.company.receipt_format ?? "ticket";
  const dash = <div className="my-2 border-t border-dashed border-recu-encre/70" />;
  const number = data ? displayNumber(data.payment_no) : "";

  return (
    <div className="mx-auto flex max-w-page flex-col gap-[18px]">
      <style>{"@media print { @page { size: 80mm auto; margin: 4mm; } }"}</style>
      <div className="flex flex-wrap items-center gap-3 print:hidden">
        {data && (
          <Link href={`/suppliers/${data.supplier.id}`} className={SECONDARY}>
            <ArrowLeft className="size-[22px]" aria-hidden />
            {p.back}
          </Link>
        )}
        <h1 className="flex-[1_1_240px] text-[28px] leading-[1.45] font-extrabold">
          {data ? p.title(number) : " "}
        </h1>
        <button
          type="button"
          onClick={() => window.print()}
          disabled={!data}
          className={cn(BUTTON, "bg-argent text-primary-foreground hover:bg-argent/90")}
        >
          <Printer className="size-[22px]" aria-hidden />
          {labels.receipt.print}
        </button>
        {data && (
          <PdfActions
            load={async () =>
              pdfFromResponse(
                await api.GET("/api/v1/settlements/{settlement_id}/payment-slip/pdf", {
                  params: { path: { settlement_id: settlementId }, query: { format } },
                  parseAs: "blob",
                }),
                `Paiement-${data.payment_no}.pdf`,
              )
            }
            title={p.title(number)}
            className={SECONDARY}
          />
        )}
      </div>
      <div className="flex justify-center rounded-carte bg-recu-fond px-4 py-8 print:block print:bg-transparent print:p-0">
        {receipt.error ? (
          <ErrorState error={receipt.error} onRetry={() => void receipt.refetch()} />
        ) : !data ? (
          <Skeleton className="h-[420px] w-[302px]" />
        ) : (
          <article
            aria-label={p.title(number)}
            className="w-[302px] bg-recu-papier px-4 pt-[18px] pb-6 font-receipt text-[13px] leading-normal text-recu-encre shadow-[0_2px_10px_var(--color-recu-ombre)] print:w-auto print:p-0 print:shadow-none"
          >
            <TicketHeader company={data.company} />
            {data.cancelled && (
              <div className="mt-2 text-center text-base font-bold">{p.cancelled}</div>
            )}
            {dash}
            <div className="text-center font-bold">{p.heading}</div>
            <Row left={data.payment_no} right={formatDateTime(data.paid_at, timeZone)} />
            <div>{p.supplier(data.supplier.name)}</div>
            {data.paid_by && <div>{p.by(data.paid_by)}</div>}
            {dash}
            {data.lines.map((line) => (
              <div key={line.debt_id} className="mb-1.5">
                <div className="font-bold">
                  {line.product_names.length ? p.delivery : p.manualDebt}
                  {t.of(formatDate(line.delivered_at, timeZone))}
                </div>
                {line.product_names.length > 0 && <div>{line.product_names.join(", ")}</div>}
                <Row left={`  ${t.principal}`} right={formatFigure(line.principal, currency)} />
                <Row left={`  ${t.paidBefore}`} right={formatFigure(line.paid_before, currency)} />
                <Row
                  className="font-bold"
                  left={`  ${t.paidNow}`}
                  right={formatFigure(line.paid_now, currency)}
                />
                <Row left={`  ${t.rest}`} right={formatFigure(line.balance_after, currency)} />
              </div>
            ))}
            {dash}
            {data.parts.map((part) => {
              const name = labels.paymentMethods[part.method];
              return (
                <Row
                  key={part.method}
                  left={part.cancelled ? t.partCancelled(name) : name}
                  right={formatAmount(part.amount, currency)}
                />
              );
            })}
            <Row
              className="text-base font-bold"
              left={p.total}
              right={formatAmount(data.amount, currency)}
            />
            <Row
              className="font-bold"
              left={p.balance}
              right={formatAmount(data.balance_after, currency)}
            />
            {dash}
            {data.company.receipt_footer && (
              <div className="text-center">{data.company.receipt_footer}</div>
            )}
            <div className="mt-2 text-center text-[11px]">{labels.receipt.madeWith}</div>
          </article>
        )}
      </div>
    </div>
  );
}
