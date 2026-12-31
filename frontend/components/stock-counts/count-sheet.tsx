"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileDown, Loader2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { FieldError } from "@/components/field-error";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { DownloadButton, saveResponse } from "@/components/spreadsheet-export";
import { useCompanyLocale } from "@/hooks/use-me";
import { api } from "@/lib/api/client";
import { errorMessage, toApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

import {
  gapInk,
  gapText,
  MomentField,
  momentIso,
  NOW,
  type CountMoment,
  type StockCount,
} from "./shared";

type Report = Schemas["CountImportReport"];

const s = labels.stockCount.sheet;
const SHOWN_ERRORS = 8;
const SHOWN_LINES = 10;

/**
 * Compter sur papier ou dans Excel : la feuille à imprimer ou à remplir, puis son retour. On
 * dit d'abord **quand** on a compté (ADR 0157) ; le fichier est vérifié, montré, et
 * enregistré seulement après confirmation.
 */
export function CountSheet({ count }: { count: StockCount }) {
  const { timeZone } = useCompanyLocale();
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [opened, setOpened] = useState(false);
  const [moment, setMoment] = useState<CountMoment>(NOW);
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState<{ file: File; report: Report } | null>(null);

  const send = useMutation({
    meta: { toastError: false },
    mutationFn: async ({ file, at, dryRun }: { file: File; at?: string; dryRun: boolean }) => {
      const body = new FormData();
      body.append("file", file);
      const result = await api.POST("/api/v1/stock-counts/{count_id}/import", {
        params: { path: { count_id: count.id }, query: { dry_run: dryRun, counted_at: at } },
        body: body as never,
        bodySerializer: (value: unknown) => value as FormData,
      });
      const details = (result.error as { error?: { details?: Partial<Report> } } | undefined)?.error
        ?.details;
      if (!result.response.ok && Array.isArray(details?.errors)) return details as Report;
      if (!result.response.ok) throw toApiError(result.response.status, result.error);
      return result.data as Report;
    },
    onSuccess: (report, { file, dryRun }) => {
      setError(null);
      if (dryRun || report.errors.length > 0) {
        setChecked({ file, report });
        return;
      }
      setChecked(null);
      setMoment(NOW);
      setOpened(false);
      toast.success(s.done(report.counted));
      void queryClient.invalidateQueries({ queryKey: queryKeys.stockCounts.all });
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  const download = (kind: "pdf" | "xlsx") => async () => {
    const options = {
      params: { path: { count_id: count.id } },
      parseAs: "blob" as const,
    };
    await saveResponse(
      kind === "pdf"
        ? await api.GET("/api/v1/stock-counts/{count_id}/sheet/pdf", options)
        : await api.GET("/api/v1/stock-counts/{count_id}/sheet/xlsx", options),
      `feuille-de-comptage.${kind}`,
    );
  };

  const report = checked?.report;
  return (
    <section
      aria-label={s.title}
      className="flex flex-col gap-4 rounded-carte border border-border bg-card p-carte"
    >
      <h2 className="text-titre-carte">{s.title}</h2>
      <div className="flex flex-wrap items-start gap-3">
        <DownloadButton
          icon={<FileDown className="size-5" aria-hidden />}
          download={download("pdf")}
        >
          {s.pdf}
        </DownloadButton>
        <DownloadButton download={download("xlsx")}>{s.xlsx}</DownloadButton>
        <SecondaryAction aria-expanded={opened} onClick={() => setOpened((value) => !value)}>
          <Upload className="size-5" aria-hidden />
          {s.send}
        </SecondaryAction>
      </div>
      {opened && (
        <div className="flex flex-col gap-4 rounded-tuile bg-stock-teinte p-4">
          <MomentField
            value={moment}
            onChange={(next) => {
              setMoment(next);
              // L'aperçu dépend de l'heure : il se refait avec elle.
              setChecked(null);
              setError(null);
            }}
          />
          <input
            ref={input}
            type="file"
            aria-label={s.choose}
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            className="sr-only"
            tabIndex={-1}
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              const at = momentIso(moment, timeZone);
              if (!file || at === null) return;
              setChecked(null);
              send.mutate({ file, at, dryRun: true });
            }}
          />
          <button
            type="button"
            disabled={send.isPending}
            onClick={() => {
              if (momentIso(moment, timeZone) === null) setError(s.whenMissing);
              else input.current?.click();
            }}
            className="inline-flex min-h-[56px] items-center justify-center gap-2 rounded-bouton bg-stock px-6 text-[19px] font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50 sm:self-start"
          >
            {send.isPending && <Loader2 className="size-5 animate-spin" aria-hidden />}
            {send.isPending ? s.checking : s.choose}
          </button>
          <FieldError message={error} />
          {report && (
            <div role="status" className="flex flex-col gap-2 rounded-champ bg-card p-4">
              {report.errors.length > 0 ? (
                <>
                  <p className="font-bold">{s.problems}</p>
                  <ul className="list-disc space-y-1 pl-5">
                    {report.errors.slice(0, SHOWN_ERRORS).map((problem) => (
                      <li key={`${problem.row}-${problem.code}`}>
                        {s.row(problem.row)} : {problem.message}
                      </li>
                    ))}
                  </ul>
                  {report.errors.length > SHOWN_ERRORS && (
                    <p>{s.more(report.errors.length - SHOWN_ERRORS)}</p>
                  )}
                </>
              ) : (
                <>
                  <p className="font-bold">{s.ready(report.counted, report.blank)}</p>
                  <h3 className="font-bold">{s.preview}</h3>
                  <ul className="flex flex-col gap-1 tabular-nums">
                    {report.lines.slice(0, SHOWN_LINES).map((line) => (
                      <li
                        key={line.row}
                        className="flex flex-wrap justify-between gap-x-3 border-t border-filet pt-1"
                      >
                        <span className="min-w-0">{line.product_name}</span>
                        <span>
                          <span className="font-bold">
                            {qtyWithUnit(line.counted_qty, line.unit)}
                          </span>
                          {count.print_expected && Number(line.gap) !== 0 && (
                            <span className={cn("font-bold", gapInk(line.gap))}>
                              {" "}
                              ({gapText(line.gap, line.unit)})
                            </span>
                          )}
                          {line.replaces !== null && (
                            <span className="text-petit">
                              {" · "}
                              {s.replaces(qtyWithUnit(line.replaces, line.unit))}
                            </span>
                          )}
                        </span>
                      </li>
                    ))}
                  </ul>
                  {report.lines.length > SHOWN_LINES && (
                    <p>{s.more(report.lines.length - SHOWN_LINES)}</p>
                  )}
                  <button
                    type="button"
                    disabled={send.isPending}
                    onClick={() =>
                      checked &&
                      send.mutate({
                        file: checked.file,
                        // L'heure vérifiée à l'aperçu, pas celle du second envoi.
                        at: checked.report.counted_at,
                        dryRun: false,
                      })
                    }
                    className="mt-1 inline-flex min-h-12 items-center justify-center gap-2 rounded-champ bg-primary px-5 font-bold text-primary-foreground outline-none hover:bg-primary/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50 sm:self-start"
                  >
                    {s.confirm}
                  </button>
                </>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
