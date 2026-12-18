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
import { ApiError, errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { saveBlob } from "@/lib/files";
import { parseDecimalInput, toInputDecimal } from "@/lib/decimal";
import { formatAmount, formatDate, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { canSharePdf, pdfFromResponse, printPdf, sharePdf } from "@/lib/pdf-share";
import { todayIn } from "@/lib/period";
import { displayNumber, quantityInputMode } from "@/lib/units";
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
    // L'état de livraison de la vente suit les bons (ADR 0139).
    void queryClient.invalidateQueries({ queryKey: queryKeys.sales.all });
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
          onConfirm={(name, day, reservations) =>
            status.mutate({
              status: "delivered",
              recipient_name: name,
              delivered_at: new Date(`${day}T12:00:00`).toISOString(),
              reservations: reservations || null,
            })
          }
        />
      )}

      <div className="flex flex-wrap items-start gap-5">
        <NoteForm note={data} disabled={!canUpdate || !data.editable} onSaved={refresh} />
      </div>
      <LinesForm
        key={`${data.id}-${data.status}`}
        note={data}
        currency={currency}
        disabled={!canUpdate || !data.editable}
        onSaved={refresh}
      />
      {data.reservations && (
        <section className="rounded-carte border border-border bg-card p-carte">
          <h2 className="text-lg font-extrabold">{t.detail.reservationsShown}</h2>
          <p className="mt-2 whitespace-pre-line">{data.reservations}</p>
        </section>
      )}
    </div>
  );
}

/**
 * Les lignes du bordereau (ADR 0139) : description, commandé, livré (modifiable tant que le
 * bon est ouvert), reste à livrer, observations. Le serveur garde le dernier mot : une
 * quantité au-delà du reste revient avec le reste permis.
 */
function LinesForm({
  note,
  currency,
  disabled,
  onSaved,
}: {
  note: Note;
  currency: string;
  disabled: boolean;
  onSaved: (note: Note) => void;
}) {
  const [values, setValues] = useState<Record<string, { qty: string; observation: string }>>(() =>
    Object.fromEntries(
      note.lines.map((line) => [
        line.sale_item_id,
        { qty: toInputDecimal(line.qty_delivered), observation: line.observation ?? "" },
      ]),
    ),
  );
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const save = useMutation({
    meta: { toastError: false },
    mutationFn: (lines: Schemas["DeliveryLineInput"][]) =>
      unwrap(
        api.PATCH("/api/v1/delivery-notes/{note_id}", {
          params: { path: { note_id: note.id } },
          body: { lines },
        }),
      ),
    onSuccess: (updated) => {
      setError(null);
      setSaved(true);
      onSaved(updated);
    },
    onError: (failure) => {
      setSaved(false);
      const remaining = failure instanceof ApiError ? failure.details?.remaining : undefined;
      setError(
        typeof remaining === "string"
          ? t.detail.tooMuch(formatQty(remaining))
          : errorMessage(failure),
      );
    },
  });
  const set = (id: string, key: "qty" | "observation", value: string) => {
    setSaved(false);
    setValues((current) => ({
      ...current,
      [id]: {
        qty: current[id]?.qty ?? "",
        observation: current[id]?.observation ?? "",
        [key]: value,
      },
    }));
  };
  const submit = () => {
    const lines: Schemas["DeliveryLineInput"][] = [];
    for (const line of note.lines) {
      const qty = parseDecimalInput(values[line.sale_item_id]?.qty ?? "");
      if (qty === null) {
        setError(t.detail.badQty(line.name));
        return;
      }
      lines.push({
        sale_item_id: line.sale_item_id,
        qty_delivered: qty,
        observation: values[line.sale_item_id]?.observation.trim() || null,
      });
    }
    save.mutate(lines);
  };
  const head = "px-2 py-2.5 text-left text-sm font-bold text-muted-foreground";
  const cell = "px-2 py-3 align-top";
  const number = cn(cell, "numeric text-right whitespace-nowrap");
  return (
    <section className="flex min-w-0 flex-col gap-3 rounded-carte border border-border bg-card p-carte">
      <h2 className="text-lg font-extrabold">{t.detail.articles}</h2>
      {!disabled && <p className="text-muted-foreground">{t.detail.linesHint}</p>}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse">
          <thead>
            <tr className="border-b border-filet">
              <th scope="col" className={head}>
                {t.detail.columns.description}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {t.detail.columns.ordered}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {t.detail.columns.delivered}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {t.detail.columns.remaining}
              </th>
              {note.show_prices && (
                <th scope="col" className={cn(head, "text-right")}>
                  {t.detail.columns.amount}
                </th>
              )}
              <th scope="col" className={head}>
                {t.detail.columns.observation}
              </th>
            </tr>
          </thead>
          <tbody>
            {note.lines.map((line) => (
              <tr key={line.sale_item_id} className="border-b border-filet last:border-b-0">
                <td className={cell}>
                  <div className="flex items-center gap-3">
                    <ProductSquare name={line.name} size="petit" />
                    <div className="min-w-0">
                      <p className="font-bold">{line.name}</p>
                      {line.description && (
                        <p className="text-sm text-muted-foreground">{line.description}</p>
                      )}
                    </div>
                  </div>
                </td>
                <td className={number}>{formatQty(line.qty_ordered)}</td>
                <td className={number}>
                  {disabled ? (
                    <span className="font-extrabold">{formatQty(line.qty_delivered)}</span>
                  ) : (
                    <input
                      inputMode={quantityInputMode(line.unit)}
                      aria-label={t.detail.deliveredOf(line.name)}
                      value={values[line.sale_item_id]?.qty ?? ""}
                      onChange={(event) => set(line.sale_item_id, "qty", event.target.value)}
                      className={cn(
                        fieldClasses("ventes"),
                        "min-h-12 w-24 px-3 text-right font-bold numeric",
                      )}
                    />
                  )}
                </td>
                <td className={number}>{formatQty(line.qty_remaining)}</td>
                {note.show_prices && (
                  <td className={number}>{formatAmount(line.amount, currency)}</td>
                )}
                <td className={cell}>
                  {disabled ? (
                    (line.observation ?? "")
                  ) : (
                    <input
                      aria-label={t.detail.observationOf(line.name)}
                      maxLength={300}
                      value={values[line.sale_item_id]?.observation ?? ""}
                      onChange={(event) =>
                        set(line.sale_item_id, "observation", event.target.value)
                      }
                      className={cn(fieldClasses("ventes"), "min-h-12 w-full min-w-40 px-3")}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <FieldError message={error} />
      <p role="status" className="font-bold text-ventes-encre">
        {saved && !save.isPending ? t.detail.linesSaved : ""}
      </p>
      {!disabled && (
        <Button
          type="button"
          disabled={save.isPending}
          onClick={submit}
          className="min-h-12 self-start bg-ventes px-6 text-[19px] font-bold hover:bg-ventes/90"
        >
          {save.isPending ? t.form.saving : t.detail.saveLines}
        </Button>
      )}
    </section>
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
  onConfirm: (name: string, day: string, reservations: string) => void;
}) {
  const [name, setName] = useState(defaultName);
  const [day, setDay] = useState(today);
  const [reservations, setReservations] = useState("");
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
      <label className="flex flex-col gap-1.5 font-bold">
        {t.detail.reservations}
        <textarea
          value={reservations}
          maxLength={500}
          rows={3}
          aria-describedby="reservations-hint"
          onChange={(event) => setReservations(event.target.value)}
          className={cn(fieldClasses("ventes"), "px-4 py-3 font-normal")}
        />
      </label>
      <p id="reservations-hint" className="-mt-1.5 text-muted-foreground">
        {t.detail.reservationsHint}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          disabled={busy || !name.trim() || !day}
          onClick={() => onConfirm(name.trim(), day, reservations.trim())}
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
