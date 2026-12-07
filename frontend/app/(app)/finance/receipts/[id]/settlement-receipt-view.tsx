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
import { whatsappLink } from "@/lib/whatsapp";

import { PdfActions } from "../../../sales/pdf-actions";
import { TicketHeader } from "../../../sales/receipt-parts";

const t = labels.receipt.settlement;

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
 * Reçu de règlement (prompt 47, bloc R ; ADR 0142), au gabarit du petit ticket : la
 * boutique, le reçu, chaque facture réglée (montant, déjà payé, payé ce jour, reste), les
 * moyens, le montant reçu et ce que le client doit encore. Montants figés par le serveur.
 * Le PDF suit le format choisi dans Réglages (ticket ou A4).
 */
export function SettlementReceiptView({ settlementId }: { settlementId: string }) {
  const { timeZone } = useCompanyLocale();
  const { data: me } = useMe();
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
  const format = me?.company.receipt_format ?? "ticket";
  const dash = <div className="my-2 border-t border-dashed border-recu-encre/70" />;
  const number = data ? displayNumber(data.receipt_no) : "";
  const shareText = data
    ? t.share(
        data.company.name,
        number,
        formatAmount(data.amount, currency),
        formatAmount(data.balance_after, currency),
      )
    : undefined;

  return (
    <div className="mx-auto flex max-w-page flex-col gap-[18px]">
      <style>{"@media print { @page { size: 80mm auto; margin: 4mm; } }"}</style>
      <div className="flex flex-wrap items-center gap-3 print:hidden">
        {data && (
          <Link href={`/customers/${data.customer.id}`} className={SECONDARY}>
            <ArrowLeft className="size-[22px]" aria-hidden />
            {t.back}
          </Link>
        )}
        <h1 className="flex-[1_1_240px] text-[28px] leading-[1.45] font-extrabold">
          {data ? t.title(number) : " "}
        </h1>
        <button
          type="button"
          onClick={() => window.print()}
          disabled={!data}
          className={cn(BUTTON, "bg-clients text-primary-foreground hover:bg-clients/90")}
        >
          <Printer className="size-[22px]" aria-hidden />
          {labels.receipt.print}
        </button>
        {data && (
          <PdfActions
            load={async () =>
              pdfFromResponse(
                await api.GET("/api/v1/settlements/{settlement_id}/receipt/pdf", {
                  params: { path: { settlement_id: settlementId }, query: { format } },
                  parseAs: "blob",
                }),
                `Recu-${data.receipt_no}.pdf`,
              )
            }
            title={t.title(number)}
            shareText={shareText}
            fallback={shareText ? whatsappLink(shareText, data.customer.phone) : undefined}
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
            aria-label={t.title(number)}
            className="w-[302px] bg-recu-papier px-4 pt-[18px] pb-6 font-receipt text-[13px] leading-normal text-recu-encre shadow-[0_2px_10px_var(--color-recu-ombre)] print:w-auto print:p-0 print:shadow-none"
          >
            <TicketHeader company={data.company} />
            {data.cancelled && (
              <div className="mt-2 text-center text-base font-bold">{t.cancelled}</div>
            )}
            {dash}
            <div className="text-center font-bold">{t.heading}</div>
            <Row left={data.receipt_no} right={formatDateTime(data.received_at, timeZone)} />
            <div>{t.customer(data.customer.name)}</div>
            {data.received_by && <div>{t.by(data.received_by)}</div>}
            {dash}
            {data.lines.map((line) => (
              <div key={line.debt_id} className="mb-1.5">
                <div className="font-bold">
                  {line.sale_no ? t.invoice(displayNumber(line.sale_no)) : t.manualDebt}
                  {line.invoice_date ? t.of(formatDate(line.invoice_date, timeZone)) : ""}
                </div>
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
              left={t.total}
              right={formatAmount(data.amount, currency)}
            />
            <Row
              className="font-bold"
              left={t.balance}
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
