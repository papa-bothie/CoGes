"use client";

import { useQuery } from "@tanstack/react-query";
import { useId } from "react";

import { FieldError } from "@/components/field-error";
import { Chip } from "@/components/kit/chip";
import { fieldClasses } from "@/components/kit/rubrique";
import { dataUrl } from "@/hooks/use-company-logo";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { api } from "@/lib/api/client";
import { toApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";
import {
  QR_CAPTION_MAX,
  QR_KINDS,
  QR_URL_MAX,
  type QrDraft,
  qrSettingOf,
  qrTarget,
} from "@/lib/receipt-qr";
import { cn } from "@/lib/utils";

const t = labels.settingsScreens.shop.qr;

/**
 * « QR code sur le ticket » (prompt 51, bloc Q, ADR 0151), dans Réglages → Boutique, au
 * gérant seul (le formulaire entier est désactivé sans `company:update`). Quatre choix en
 * puces ; un aperçu fabriqué par le serveur (rien n'est appelé sur Internet), à scanner
 * avec son téléphone avant d'enregistrer. Le réglage part avec le reste du formulaire.
 */
export function ReceiptQrField({
  value,
  onChange,
  error,
  canEdit,
}: {
  value: QrDraft;
  onChange: (next: QrDraft) => void;
  error?: string;
  canEdit: boolean;
}) {
  const id = useId();
  const set = <K extends keyof QrDraft>(key: K, next: QrDraft[K]) =>
    onChange({ ...value, [key]: next });
  const check = qrSettingOf(useDebouncedValue(value, 400));
  const target = check.setting ? qrTarget(check.setting) : null;

  const preview = useQuery({
    queryKey: queryKeys.receiptQrPreview(target),
    enabled: canEdit && target !== null,
    staleTime: Infinity,
    queryFn: async () => {
      const setting = check.setting!;
      const {
        data,
        error: failure,
        response,
      } = await api.GET("/api/v1/companies/me/receipt-qr/preview", {
        parseAs: "blob",
        params: {
          query:
            setting.kind === "whatsapp"
              ? { kind: "whatsapp", number: setting.number }
              : setting.kind === "none"
                ? { kind: "link" }
                : { kind: setting.kind, url: setting.url },
        },
      });
      if (!response.ok || !data) throw toApiError(response.status, failure);
      return dataUrl(data as Blob);
    },
  });

  const input = cn(fieldClasses("ventes"), "min-h-[54px] px-3.5 text-[17px]");
  return (
    <fieldset className="flex flex-col gap-3 rounded-champ border border-filet p-4">
      <legend className="px-1 text-[17px] font-bold">{t.title}</legend>
      <span id={`${id}-where`} className="font-bold">
        {t.where}
      </span>
      <div role="group" aria-labelledby={`${id}-where`} className="flex flex-wrap gap-2">
        {QR_KINDS.map((kind) => (
          <Chip
            key={kind}
            selected={value.kind === kind}
            aria-pressed={value.kind === kind}
            className="text-[15px]"
            onClick={() => set("kind", kind)}
          >
            {t.kinds[kind]}
          </Chip>
        ))}
      </div>

      {value.kind === "whatsapp" && (
        <div>
          <label htmlFor={`${id}-number`} className="mb-1.5 block font-bold">
            {t.number}
          </label>
          <input
            id={`${id}-number`}
            className={cn(input, "numeric")}
            inputMode="tel"
            autoComplete="tel"
            value={value.number}
            maxLength={24}
            aria-describedby={`${id}-number-hint`}
            aria-invalid={Boolean(error)}
            onChange={(event) => set("number", event.target.value)}
          />
          <p id={`${id}-number-hint`} className="mt-1 text-muted-foreground">
            {t.numberHint}
          </p>
        </div>
      )}
      {(value.kind === "google_review" || value.kind === "link") && (
        <div>
          <label htmlFor={`${id}-url`} className="mb-1.5 block font-bold">
            {t.url}
          </label>
          <input
            id={`${id}-url`}
            className={input}
            type="url"
            inputMode="url"
            placeholder="https://"
            value={value.url}
            maxLength={QR_URL_MAX}
            aria-describedby={`${id}-url-hint`}
            aria-invalid={Boolean(error)}
            onChange={(event) => set("url", event.target.value)}
          />
          <p id={`${id}-url-hint`} className="mt-1 text-muted-foreground">
            {t.urlHint}
          </p>
        </div>
      )}
      {value.kind !== "none" && (
        <div>
          <div className="mb-1.5 flex items-baseline justify-between gap-2">
            <label htmlFor={`${id}-caption`} className="font-bold">
              {t.caption}
            </label>
            <span className="numeric text-muted-foreground" aria-hidden>
              {t.count(value.caption.length, QR_CAPTION_MAX)}
            </span>
          </div>
          <input
            id={`${id}-caption`}
            className={input}
            value={value.caption}
            maxLength={QR_CAPTION_MAX}
            aria-describedby={`${id}-caption-hint`}
            onChange={(event) => set("caption", event.target.value)}
          />
          <p id={`${id}-caption-hint`} className="mt-1 text-muted-foreground">
            {t.captionHint}
          </p>
        </div>
      )}
      <FieldError message={error} />

      {target && (
        <div className="flex flex-wrap items-center gap-4" aria-live="polite">
          {preview.data ? (
            // Image locale (`data:`) fabriquée par le serveur : `next/image` n'y gagne rien.
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={preview.data}
              alt={t.previewAlt(target)}
              width={132}
              height={132}
              className="rounded-champ border border-filet [image-rendering:pixelated]"
            />
          ) : (
            <p className="text-muted-foreground">{t.loading}</p>
          )}
          <div className="min-w-0 flex-1">
            <p className="font-bold">{t.preview}</p>
            <p className="break-all text-muted-foreground">{t.leadsTo(target)}</p>
            <p>{t.tryIt}</p>
            {value.caption.trim() && <p className="mt-1 font-bold">{value.caption.trim()}</p>}
          </div>
        </div>
      )}
    </fieldset>
  );
}
