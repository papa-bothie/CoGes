"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Check,
  Copy,
  Download,
  Handshake,
  Loader2,
  Pencil,
  Printer,
  Share2,
  ShoppingCart,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { ReactNode } from "react";
import { toast } from "sonner";

import { ErrorState } from "@/components/error-state";
import { ProductSquare } from "@/components/kit/list-row";
import { useSaleDeliveryNotes } from "@/components/sales/delivery-note-button";
import { QuoteStatusPill } from "@/components/sales/quote-status";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal } from "@/lib/decimal";
import { saveBlob } from "@/lib/files";
import { formatAmount, formatDate } from "@/lib/format";
import { VatRecap } from "@/components/sales/vat-recap";
import { labels } from "@/lib/labels";
import { canSharePdf, pdfFromResponse, printPdf, sharePdf } from "@/lib/pdf-share";
import { displayNumber, documentQty } from "@/lib/units";
import { cn } from "@/lib/utils";
import { whatsappLink } from "@/lib/whatsapp";

import { rateToPercent } from "../quote-editor";

type QuoteDetail = Schemas["QuoteDetail"];
type Target = Schemas["QuoteStatusChange"]["status"];

const t = labels.quotes.detail;

const TILE = cn(
  "flex min-h-24 flex-[1_1_150px] flex-col items-center justify-center gap-2 rounded-[18px] border-2 border-input bg-card p-2.5 text-center font-bold text-foreground",
  "outline-none hover:border-ventes hover:text-ventes-encre focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60",
);

/** Les changements de statut proposés, selon le statut actuel (mêmes règles que le serveur). */
export function nextStatuses(status: QuoteDetail["status"]): Target[] {
  switch (status) {
    case "draft":
      return ["accepted", "refused"];
    case "sent":
      return ["negotiating", "accepted", "refused"];
    case "negotiating":
      return ["accepted", "refused"];
    case "accepted":
      return ["negotiating", "refused"];
    default:
      return [];
  }
}

/**
 * Fiche d'un devis (ADR 0136) : numéro, client, validité, état ; partager le PDF (WhatsApp
 * proposé par le téléphone, sinon téléchargement puis WhatsApp) le passe en « envoyé » ;
 * accepté, refusé, en négociation en un geste ; « Transformer en vente » ouvre la vente
 * préremplie ; « Dupliquer » ; le suivi Devis → Vente.
 */
export function QuoteDetailView({ quoteId }: { quoteId: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { data: me } = useMe();
  const { timeZone, currency } = useCompanyLocale();
  const canUpdate = usePermission("quotes:update");
  const canCreate = usePermission("quotes:create");
  const canConvert = usePermission("quotes:convert");

  const quote = useQuery({
    queryKey: queryKeys.quotes.detail(quoteId),
    queryFn: () =>
      unwrap(api.GET("/api/v1/quotes/{quote_id}", { params: { path: { quote_id: quoteId } } })),
  });

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: queryKeys.quotes.all });
  };
  const status = useMutation({
    meta: { toastError: false },
    mutationFn: (target: Target) =>
      unwrap(
        api.POST("/api/v1/quotes/{quote_id}/status", {
          params: { path: { quote_id: quoteId } },
          body: { status: target },
        }),
      ),
    onSuccess: refresh,
    onError: (error) => toast.error(errorMessage(error)),
  });
  const loadPdf = async () =>
    pdfFromResponse(
      await api.GET("/api/v1/quotes/{quote_id}/pdf", {
        params: { path: { quote_id: quoteId } },
        parseAs: "blob",
      }),
      `Devis-${displayNumber(quote.data?.quote_no ?? "")}.pdf`,
    );
  const markSent = async () => {
    if (quote.data?.status === "draft" && canUpdate) {
      await status.mutateAsync("sent");
      toast.success(t.sentToast);
    }
  };
  const share = useMutation({
    meta: { toastError: false },
    mutationFn: async (text: string) => {
      const outcome = await sharePdf(await loadPdf(), {
        title: t.shareTitle(displayNumber(quote.data!.quote_no)),
        text,
      });
      if (outcome !== "cancelled") await markSent();
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const download = useMutation({
    meta: { toastError: false },
    mutationFn: async () => {
      const pdf = await loadPdf();
      saveBlob(pdf.blob, pdf.filename);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const print = useMutation({
    meta: { toastError: false },
    mutationFn: async () =>
      printPdf(await loadPdf(), { title: t.shareTitle(displayNumber(quote.data!.quote_no)) }),
    onError: (error) => toast.error(errorMessage(error)),
  });
  const convert = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/quotes/{quote_id}/convert", { params: { path: { quote_id: quoteId } } }),
      ),
    onSuccess: async (result) => {
      await refresh();
      router.push(`/sales/${result.sale_id}/edit`);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const duplicate = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/quotes/{quote_id}/duplicate", {
          params: { path: { quote_id: quoteId } },
        }),
      ),
    onSuccess: async (copy) => {
      await refresh();
      router.push(`/sales/quotes/${copy.id}`);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  if (quote.isError) return <ErrorState error={quote.error} onRetry={() => void quote.refetch()} />;
  if (!quote.data) return <Skeleton className="mx-auto h-96 w-full max-w-page rounded-carte" />;
  const data = quote.data;
  const no = displayNumber(data.quote_no);
  const until = formatDate(data.valid_until, timeZone);
  const shareText = t.shareText(
    me?.company.name ?? "",
    no,
    formatAmount(data.total, currency),
    until,
  );
  const draftSale = data.sale?.status === "draft" ? data.sale : null;
  const busy =
    status.isPending ||
    share.isPending ||
    convert.isPending ||
    duplicate.isPending ||
    download.isPending ||
    print.isPending;

  const onShare = () => {
    // Sans partage de fichier : le PDF est téléchargé et WhatsApp s'ouvre au clic, avant
    // tout `await` (une fenêtre ouverte après serait bloquée).
    if (!canSharePdf())
      window.open(whatsappLink(shareText, data.customer_phone), "_blank", "noopener,noreferrer");
    share.mutate(shareText);
  };

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <Link
        href="/sales/quotes"
        className="inline-flex min-h-11 items-center gap-2 self-start font-bold text-ventes hover:text-ventes-encre pointer-coarse:min-h-12"
      >
        <ArrowLeft className="size-[22px]" aria-hidden />
        {t.back}
      </Link>

      <div className="flex flex-wrap items-center gap-4">
        <div className="flex-[1_1_300px]">
          <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">
            {labels.quotes.number(no)}
          </h1>
          <p className="text-lg text-muted-foreground">
            {labels.quotes.issuedOn(formatDate(data.issued_on, timeZone))} ·{" "}
            {labels.quotes.validUntil(until)}
          </p>
          {data.expires_in_days !== null && (
            <p className="font-bold text-stock-encre">
              {labels.quotes.expiresIn(data.expires_in_days)}
            </p>
          )}
        </div>
        <QuoteStatusPill status={data.status} className="px-[18px] py-2.5 text-lg" />
      </div>

      <div className="flex flex-wrap gap-2.5">
        {data.convertible && canConvert && (
          <button
            type="button"
            disabled={busy}
            onClick={() => convert.mutate()}
            className={cn(TILE, "border-ventes bg-ventes-teinte text-ventes-encre")}
          >
            {convert.isPending ? (
              <Loader2 className="size-7 animate-spin" aria-hidden />
            ) : (
              <ShoppingCart className="size-7" aria-hidden />
            )}
            {draftSale ? t.openSale : t.convert}
          </button>
        )}
        <button type="button" disabled={busy} onClick={onShare} className={TILE}>
          {share.isPending ? (
            <Loader2 className="size-7 animate-spin" aria-hidden />
          ) : (
            <Share2 className="size-7" aria-hidden />
          )}
          {t.send}
        </button>
        <button
          type="button"
          disabled={busy || download.isPending}
          onClick={() => download.mutate()}
          className={TILE}
        >
          <Download className="size-7" aria-hidden />
          {t.download}
        </button>
        <button
          type="button"
          disabled={busy || print.isPending}
          onClick={() => print.mutate()}
          className={TILE}
        >
          {print.isPending ? (
            <Loader2 className="size-7 animate-spin" aria-hidden />
          ) : (
            <Printer className="size-7" aria-hidden />
          )}
          {t.print}
        </button>
        {data.editable && canUpdate && (
          <Link href={`/sales/quotes/${data.id}/edit`} className={TILE}>
            <Pencil className="size-7" aria-hidden />
            {t.edit}
          </Link>
        )}
        {canCreate && (
          <button type="button" disabled={busy} onClick={() => duplicate.mutate()} className={TILE}>
            <Copy className="size-7" aria-hidden />
            {t.duplicate}
          </button>
        )}
      </div>

      {canUpdate && nextStatuses(data.status).length > 0 && (
        <div className="flex flex-wrap gap-2.5">
          {nextStatuses(data.status).map((target) => (
            <StatusButton
              key={target}
              target={target}
              disabled={busy}
              onClick={() => status.mutate(target)}
            />
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-start gap-5">
        <section className="min-w-0 flex-[3_1_480px] rounded-carte border border-border bg-card p-carte">
          <p className="text-lg font-bold">{data.customer_name ?? "—"}</p>
          <p className="numeric text-muted-foreground">
            {data.customer_phone ?? (data.is_quick_customer ? t.quickCustomer : " ")}
          </p>
          {data.lines.map((line) => (
            <div key={line.id} className="mt-3 flex items-center gap-3 border-t border-filet pt-3">
              <ProductSquare name={line.label} size="petit" />
              <div className="min-w-0 flex-1">
                <p className="font-bold">{line.label}</p>
                <p className="numeric text-muted-foreground">
                  {t.lineQty(
                    documentQty(line.qty, line.unit),
                    formatAmount(line.unit_price, currency),
                  )}
                </p>
                {compareDecimal(line.discount, "0") === 1 && (
                  <p className="text-sm font-bold text-ventes-encre">
                    {t.discount(formatAmount(line.discount, currency))}
                  </p>
                )}
              </div>
              <span className="text-lg font-extrabold numeric">
                {formatAmount(line.line_total, currency)}
              </span>
            </div>
          ))}
          {data.note && (
            <p className="mt-3 border-t border-filet pt-3 text-muted-foreground">{data.note}</p>
          )}
        </section>

        <section className="flex min-w-0 flex-[2_1_320px] flex-col gap-3 rounded-carte border border-border bg-card p-carte">
          {compareDecimal(data.discount_total, "0") === 1 && (
            <Row label={t.discounts} value={`-${formatAmount(data.discount_total, currency)}`} />
          )}
          {compareDecimal(data.global_discount_total, "0") === 1 && (
            <Row
              label={t.globalDiscount(
                data.global_discount?.rate ? rateToPercent(data.global_discount.rate) : null,
              )}
              value={`-${formatAmount(data.global_discount_total, currency)}`}
            />
          )}
          {data.with_vat ? (
            <VatRecap sale={data} currency={currency} />
          ) : (
            compareDecimal(data.tax_total, "0") === 1 && (
              <Row label={t.tax} value={formatAmount(data.tax_total, currency)} />
            )
          )}
          <div className="flex items-baseline justify-between rounded-champ bg-ventes-teinte px-4 py-3.5">
            <span className="text-lg font-bold">
              {data.with_vat ? labels.vat.totalTtc : t.total}
            </span>
            <span className="text-[30px] leading-tight font-extrabold numeric text-ventes-encre">
              {formatAmount(data.total, currency)}
            </span>
          </div>
          <div>
            <h2 className="mb-1 font-bold">{t.history}</h2>
            <ol className="flex flex-col gap-1">
              <li>{t.historyQuote(no)}</li>
              {data.sale && (
                <li>
                  <Link
                    href={
                      data.sale.status === "draft"
                        ? `/sales/${data.sale.id}/edit`
                        : `/sales/${data.sale.id}`
                    }
                    className="font-bold text-ventes-encre underline-offset-4 hover:underline"
                  >
                    → {t.historySale(displayNumber(data.sale.sale_no))}
                  </Link>
                </li>
              )}
              {data.sale?.status === "confirmed" && <DeliveryLink saleId={data.sale.id} />}
            </ol>
          </div>
        </section>
      </div>
    </div>
  );
}

/** Les bons de livraison de la vente née du devis : DEV → Vente → BL (un ou plusieurs). */
function DeliveryLink({ saleId }: { saleId: string }) {
  const notes = useSaleDeliveryNotes(saleId);
  if (!notes.data?.length) return null;
  return (
    <>
      {[...notes.data].reverse().map((note) => (
        <li key={note.id}>
          <Link
            href={`/sales/deliveries/${note.id}`}
            className="font-bold text-ventes-encre underline-offset-4 hover:underline"
          >
            → {t.historyDelivery(displayNumber(note.delivery_no))}
          </Link>
        </li>
      ))}
    </>
  );
}

const STATUS_ICONS: Record<Target, ReactNode> = {
  sent: <Share2 className="size-5" aria-hidden />,
  negotiating: <Handshake className="size-5" aria-hidden />,
  accepted: <Check className="size-5" aria-hidden />,
  refused: <X className="size-5" aria-hidden />,
};

function StatusButton({
  target,
  disabled,
  onClick,
}: {
  target: Target;
  disabled: boolean;
  onClick: () => void;
}) {
  const text = { sent: t.send, negotiating: t.negotiating, accepted: t.accept, refused: t.refuse }[
    target
  ];
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "inline-flex min-h-12 items-center gap-2 rounded-champ border-2 px-4 font-bold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60",
        target === "refused" ? "border-depenses-anneau text-depenses-encre" : "border-input",
      )}
    >
      {STATUS_ICONS[target]}
      {text}
    </button>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between px-1">
      <span>{label}</span>
      <span className="font-bold numeric">{value}</span>
    </div>
  );
}
