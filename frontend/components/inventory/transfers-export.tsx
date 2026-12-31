"use client";

import { FileDown } from "lucide-react";
import { useId } from "react";

import { PeriodChoice, usePeriodChoice } from "@/components/period-choice";
import { DownloadButton, saveResponse } from "@/components/spreadsheet-export";
import { usePermission } from "@/hooks/use-permission";
import { TRANSFER_EXPORTS } from "@/lib/access";
import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";

const t = labels.pdfExport;

/**
 * L'historique des transferts sur une période, en PDF ou en Excel (prompt 49 F3, ADR 0149) :
 * quand, dans quel sens, quoi, qui. Masqué sans les droits de l'état du stock (lire le
 * stock et exporter) ; le serveur les revérifie.
 */
export function TransfersExport() {
  const allowed = usePermission(TRANSFER_EXPORTS);
  const id = useId();
  const time = usePeriodChoice();
  if (!allowed) return null;

  const chosen = time.period;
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
      <PeriodChoice state={time} />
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
