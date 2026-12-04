"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CircleX,
  Download,
  Printer,
  Loader2,
  PackageCheck,
  Share2,
  Truck,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { ErrorState } from "@/components/error-state";
import { FieldError } from "@/components/field-error";
import { ProductSquare } from "@/components/kit/list-row";
import { fieldClasses } from "@/components/kit/rubrique";
import { DeliveryStatusPill } from "@/components/sales/delivery-status";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { saveBlob } from "@/lib/files";
import { formatAmount, formatDate, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { canSharePdf, pdfFromResponse, printPdf, sharePdf } from "@/lib/pdf-share";
import { todayIn } from "@/lib/period";
import { displayNumber } from "@/lib/units";
import { cn } from "@/lib/utils";
import { whatsappLink } from "@/lib/whatsapp";

type Note = Schemas["DeliveryNoteDetail"];
type Update = Schemas["DeliveryNoteUpdate"];

const t = labels.deliveries;
const FIELDS = [
  ["address", t.form.address, 300, undefined],
  ["district", t.form.district, 120, undefined],
  ["landmark", t.form.landmark, 300, t.form.landmarkExample],
  ["recipient_name", t.form.recipientName, 120, undefined],
  ["recipient_phone", t.form.recipientPhone, 32, undefined],
  ["courier", t.form.courier, 120, undefined],
] as const;

const TILE = cn(
  "flex min-h-24 flex-[1_1_150px] flex-col items-center justify-center gap-2 rounded-[18px] border-2 border-input bg-card p-2.5 text-center font-bold text-foreground",
  "outline-none hover:border-ventes hover:text-ventes-encre focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60",
);

/**
 * Fiche d'un bon de livraison (ADR 0136) : la vente et sa facture, le client, l'adresse et
 * le récepteur, les articles de la vente (jamais recopiés), prix masqués par défaut ;
 * « Partie en livraison », « Livré » (date et récepteur), « Annuler » ; partager le PDF ;
 * « Faire un retour » pour une livraison ratée ou une marchandise renvoyée.
 */
export function DeliveryDetailView({ noteId }: { noteId: string }) {
  const queryClient = useQueryClient();
  const { data: me } = useMe();
  const { timeZone, currency } = useCompanyLocale();
  const canUpdate = usePermission("deliveries:update");
  const canReturn = usePermission("sale_returns:create");
  const [delivering, setDelivering] = useState(false);

  const note = useQuery({
    queryKey: queryKeys.deliveries.detail(noteId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/delivery-notes/{note_id}", { params: { path: { note_id: noteId } } }),
      ),
  });
  const refresh = (updated: Note) => {
    queryClient.setQueryData(queryKeys.deliveries.detail(noteId), updated);
    void queryClient.invalidateQueries({ queryKey: queryKeys.deliveries.all });
  };
  const status = useMutation({
    meta: { toastError: false },
    mutationFn: (body: Schemas["DeliveryStatusChange"]) =>
      unwrap(
        api.POST("/api/v1/delivery-notes/{note_id}/status", {
          params: { path: { note_id: noteId } },
          body,
        }),
      ),
    onSuccess: (updated) => {
      setDelivering(false);
      refresh(updated);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const loadPdf = async () =>
    pdfFromResponse(
      await api.GET("/api/v1/delivery-notes/{note_id}/pdf", {
        params: { path: { note_id: noteId } },
        parseAs: "blob",
      }),
      `Bon-de-livraison-${displayNumber(note.data?.delivery_no ?? "")}.pdf`,
    );
  const share = useMutation({
    meta: { toastError: false },
    mutationFn: async (text: string) =>
      sharePdf(await loadPdf(), {
        title: t.detail.shareTitle(displayNumber(note.data!.delivery_no)),
        text,
      }),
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
      printPdf(await loadPdf(), {
        title: t.detail.shareTitle(displayNumber(note.data!.delivery_no)),
      }),
    onError: (error) => toast.error(errorMessage(error)),
  });

  if (note.isError) return <ErrorState error={note.error} onRetry={() => void note.refetch()} />;
  if (!note.data) return <Skeleton className="mx-auto h-96 w-full max-w-page rounded-carte" />;
  const data = note.data;
  const no = displayNumber(data.delivery_no);
  const saleNo = displayNumber(data.sale.sale_no);
  const text = t.detail.shareText(me?.company.name ?? "", no);
  const busy = status.isPending || share.isPending || download.isPending || print.isPending;

  const onShare = () => {
    if (!canSharePdf())
      window.open(whatsappLink(text, data.recipient_phone), "_blank", "noopener,noreferrer");
    share.mutate(text);
  };

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <Link
        href="/sales/deliveries"
        className="inline-flex min-h-11 items-center gap-2 self-start font-bold text-ventes hover:text-ventes-encre pointer-coarse:min-h-12"
      >
        <ArrowLeft className="size-[22px]" aria-hidden />
        {t.detail.back}
      </Link>

      <div className="flex flex-wrap items-center gap-4">
        <div className="flex-[1_1_300px]">
          <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.number(no)}</h1>
          <p className="text-lg text-muted-foreground">
            <Link
              href={`/sales/${data.sale.id}`}
              className="font-bold text-ventes-encre hover:underline"
            >
              {t.detail.sale(saleNo)}
            </Link>{" "}
            ·{" "}
            <Link
              href={`/sales/${data.sale.id}/receipt`}
              className="font-bold text-ventes-encre hover:underline"
            >
              {t.detail.invoice(saleNo)}
            </Link>
            {data.sale.quote_id && (
              <>
                {" "}
                ·{" "}
                <Link
                  href={`/sales/quotes/${data.sale.quote_id}`}
                  className="font-bold text-ventes-encre hover:underline"
                >
                  {labels.quotes.title}
                </Link>
              </>
            )}
          </p>
          {data.delivered_at && (
            <p className="text-muted-foreground">
              {t.detail.deliveredAt} : {formatDate(data.delivered_at, timeZone)}
            </p>
          )}
        </div>
        <DeliveryStatusPill status={data.status} className="px-[18px] py-2.5 text-lg" />
      </div>

      <div className="flex flex-wrap gap-2.5">
        {canUpdate && data.status === "to_deliver" && (
          <button
            type="button"
            disabled={busy}
            onClick={() => status.mutate({ status: "in_transit" })}
            className={TILE}
          >
            <Truck className="size-7" aria-hidden />
            {t.detail.start}
          </button>
        )}
        {canUpdate && data.editable && (
          <button
            type="button"
            disabled={busy}
            onClick={() => setDelivering(true)}
            className={cn(TILE, "border-ventes bg-ventes-teinte text-ventes-encre")}
          >
            <PackageCheck className="size-7" aria-hidden />
            {t.detail.deliver}
          </button>
        )}
        <button type="button" disabled={busy} onClick={onShare} className={TILE}>
          {share.isPending ? (
            <Loader2 className="size-7 animate-spin" aria-hidden />
          ) : (
            <Share2 className="size-7" aria-hidden />
          )}
          {t.detail.share}
        </button>
        <button type="button" disabled={busy} onClick={() => download.mutate()} className={TILE}>
          <Download className="size-7" aria-hidden />
          {t.detail.download}
        </button>
        <button type="button" disabled={busy} onClick={() => print.mutate()} className={TILE}>
          {print.isPending ? (
            <Loader2 className="size-7 animate-spin" aria-hidden />
          ) : (
            <Printer className="size-7" aria-hidden />
          )}
          {t.detail.print}
        </button>
        {canReturn && (
          <Link href={`/sales/${data.sale.id}/returns/new`} className={TILE}>
            <Undo2 className="size-7" aria-hidden />
            {t.detail.doReturn}
          </Link>
        )}
        {canUpdate && data.editable && (
          <button
            type="button"
            disabled={busy}
            onClick={() => status.mutate({ status: "cancelled" })}
            className={cn(TILE, "border-depenses-anneau text-depenses-encre")}
          >
            <CircleX className="size-7" aria-hidden />
            {t.detail.cancel}
          </button>
        )}
      </div>
      {canReturn && <p className="text-muted-foreground">{t.detail.returnHint}</p>}

      {delivering && (
        <DeliverForm
          defaultName={data.recipient_name ?? data.customer_name ?? ""}
          today={todayIn(timeZone)}
          busy={status.isPending}
          onCancel={() => setDelivering(false)}
          onConfirm={(name, day) =>
            status.mutate({
              status: "delivered",
              recipient_name: name,
              delivered_at: new Date(`${day}T12:00:00`).toISOString(),
            })
          }
        />
      )}

      <div className="flex flex-wrap items-start gap-5">
        <NoteForm note={data} disabled={!canUpdate || !data.editable} onSaved={refresh} />
        <section className="min-w-0 flex-[2_1_320px] rounded-carte border border-border bg-card p-carte">
          <h2 className="text-lg font-extrabold">{t.detail.articles}</h2>
          {data.lines.map((line) => (
            <div
              key={line.product_id}
              className="mt-3 flex items-center gap-3 border-t border-filet pt-3"
            >
              <ProductSquare name={line.name} size="petit" />
              <div className="min-w-0 flex-1">
                <p className="font-bold">{line.name}</p>
                <p className="numeric text-muted-foreground">{t.detail.qty(formatQty(line.qty))}</p>
              </div>
              {data.show_prices && (
                <span className="font-extrabold numeric">
                  {formatAmount(line.line_total, currency)}
                </span>
              )}
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}

function DeliverForm({
  defaultName,
  today,
  busy,
  onCancel,
  onConfirm,
}: {
  defaultName: string;
  today: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (name: string, day: string) => void;
}) {
  const [name, setName] = useState(defaultName);
  const [day, setDay] = useState(today);
  return (
    <section className="flex flex-col gap-3 rounded-carte border-2 border-ventes bg-card p-carte">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 font-bold">
          {t.detail.receivedBy}
          <input
            value={name}
            maxLength={120}
            onChange={(event) => setName(event.target.value)}
            className={cn(
              fieldClasses("ventes"),
              "min-h-14 px-4 font-normal placeholder:text-muted-foreground",
            )}
          />
        </label>
        <label className="flex flex-col gap-1.5 font-bold">
          {t.detail.deliveredAt}
          <input
            type="date"
            value={day}
            max={today}
            onChange={(event) => setDay(event.target.value)}
            className={cn(
              fieldClasses("ventes"),
              "min-h-14 px-4 font-normal placeholder:text-muted-foreground",
            )}
          />
        </label>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          disabled={busy || !name.trim() || !day}
          onClick={() => onConfirm(name.trim(), day)}
          className="min-h-12 bg-ventes text-[19px] font-bold hover:bg-ventes/90"
        >
          {t.detail.confirmDelivered}
        </Button>
        <Button type="button" variant="outline" className="min-h-12" onClick={onCancel}>
          {labels.common.cancel}
        </Button>
      </div>
    </section>
  );
}

function NoteForm({
  note,
  disabled,
  onSaved,
}: {
  note: Note;
  disabled: boolean;
  onSaved: (note: Note) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(FIELDS.map(([key]) => [key, note[key] ?? ""])),
  );
  const [comment, setComment] = useState(note.note ?? "");
  const [showPrices, setShowPrices] = useState(note.show_prices);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const save = useMutation({
    meta: { toastError: false },
    mutationFn: () => {
      const body: Update = {
        ...Object.fromEntries(FIELDS.map(([key]) => [key, values[key]?.trim() || null])),
        note: comment.trim() || null,
        show_prices: showPrices,
      };
      return unwrap(
        api.PATCH("/api/v1/delivery-notes/{note_id}", {
          params: { path: { note_id: note.id } },
          body,
        }),
      );
    },
    onSuccess: (updated) => {
      setError(null);
      setSaved(true);
      onSaved(updated);
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  return (
    <section className="flex min-w-0 flex-[3_1_420px] flex-col gap-3 rounded-carte border border-border bg-card p-carte">
      <p className="text-lg font-bold">{note.customer_name ?? labels.sales.anonymous}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        {FIELDS.map(([key, label, max, example]) => (
          <label key={key} className="flex flex-col gap-1.5 font-bold">
            {label}
            <input
              value={values[key] ?? ""}
              maxLength={max}
              placeholder={example}
              disabled={disabled}
              type={key === "recipient_phone" ? "tel" : "text"}
              onChange={(event) =>
                setValues((current) => ({ ...current, [key]: event.target.value }))
              }
              className={cn(
                fieldClasses("ventes"),
                "min-h-14 px-4 font-normal placeholder:text-muted-foreground",
              )}
            />
          </label>
        ))}
      </div>
      <label className="flex flex-col gap-1.5 font-bold">
        {t.form.note}
        <textarea
          value={comment}
          maxLength={1000}
          rows={2}
          disabled={disabled}
          onChange={(event) => setComment(event.target.value)}
          className={cn(fieldClasses("ventes"), "px-4 py-3 font-normal")}
        />
      </label>
      <label className="flex min-h-12 items-center gap-3 font-bold">
        <input
          type="checkbox"
          checked={showPrices}
          disabled={disabled}
          onChange={(event) => setShowPrices(event.target.checked)}
          aria-describedby="show-prices-hint"
          className="size-6 accent-ventes"
        />
        {t.form.showPrices}
      </label>
      <p id="show-prices-hint" className="-mt-2 text-muted-foreground">
        {t.form.showPricesHint}
      </p>
      <FieldError message={error} />
      <p role="status" className="font-bold text-ventes-encre">
        {saved && !save.isPending ? t.form.saved : ""}
      </p>
      {!disabled && (
        <Button
          type="button"
          disabled={save.isPending}
          onClick={() => save.mutate()}
          className="min-h-12 self-start bg-ventes px-6 text-[19px] font-bold hover:bg-ventes/90"
        >
          {save.isPending ? t.form.saving : t.form.save}
        </Button>
      )}
    </section>
  );
}
