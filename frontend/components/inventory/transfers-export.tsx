"use client";

import { FileDown } from "lucide-react";
import { useId, useState } from "react";

import { FieldError } from "@/components/field-error";
import { Chip } from "@/components/kit/chip";
import { fieldClasses } from "@/components/kit/rubrique";
import { DownloadButton, saveResponse } from "@/components/spreadsheet-export";
import { useCompanyLocale } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { TRANSFER_EXPORTS } from "@/lib/access";
import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";
import { pdfPeriod, type PdfPeriod, type PdfPeriodChoice } from "@/lib/pdf-export";
import { todayIn } from "@/lib/period";

const t = labels.pdfExport;
const CHOICES: readonly PdfPeriodChoice[] = ["day", "week", "month", "custom"];

/**
 * L'historique des transferts sur une période, en PDF ou en Excel (prompt 49 F3, ADR 0149) :
 * quand, dans quel sens, quoi, qui. Masqué sans les droits de l'état du stock (lire le
 * stock et exporter) ; le serveur les revérifie.
 */
export function TransfersExport() {
  const allowed = usePermission(TRANSFER_EXPORTS);
  const { timeZone } = useCompanyLocale();
  const id = useId();
  const [choice, setChoice] = useState<PdfPeriodChoice>("month");
  const [custom, setCustom] = useState({ from: "", to: "" });
  if (!allowed) return null;

  const chosen: PdfPeriod | null = pdfPeriod(choice, todayIn(timeZone), custom);
  const download = (format: "pdf" | "xlsx") => async () => {
    if (chosen === null) return;
    const query = { params: { query: chosen }, parseAs: "blob" as const };
    await saveResponse(
      format === "pdf"
        ? await api.GET("/api/v1/analytics/transfers/pdf", query)
        : await api.GET("/api/v1/analytics/transfers/xlsx", query),
      `transferts.${format}`,
    );
  };

  return (
    <section aria-labelledby={`${id}-titre`} className="flex flex-col gap-3">
      <h2 id={`${id}-titre`} className="text-titre-carte">
        {t.transfers}
      </h2>
      <span id={`${id}-periode`} className="font-bold">
        {t.period}
      </span>
      <div role="group" aria-labelledby={`${id}-periode`} className="flex flex-wrap gap-2">
        {CHOICES.map((value) => (
          <Chip
            key={value}
            rubrique="stock"
            selected={choice === value}
            aria-pressed={choice === value}
            onClick={() => setChoice(value)}
          >
            {t.choices[value]}
          </Chip>
        ))}
      </div>
      {choice === "custom" && (
        <div className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-3">
          {(["from", "to"] as const).map((edge) => (
            <label key={edge} className="flex flex-col gap-1 font-bold">
              {t[edge]}
              <input
                type="date"
                className={fieldClasses("stock")}
                value={custom[edge]}
                onChange={(event) =>
                  setCustom((current) => ({ ...current, [edge]: event.target.value }))
                }
              />
            </label>
          ))}
        </div>
      )}
      {/* Des dates absentes ou trop éloignées : rien ne part, la règle s'écrit ici. */}
      <FieldError
        message={chosen === null && custom.from && custom.to ? t.invalidPeriod : undefined}
      />
      <div className="flex flex-wrap items-start gap-2.5">
        <DownloadButton
          disabled={chosen === null}
          download={download("pdf")}
          icon={<FileDown className="size-5" aria-hidden />}
        >
          {t.button}
        </DownloadButton>
        <DownloadButton disabled={chosen === null} download={download("xlsx")}>
          {t.excel}
        </DownloadButton>
      </div>
    </section>
  );
}
