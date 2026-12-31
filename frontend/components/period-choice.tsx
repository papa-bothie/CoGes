"use client";

import { useId, useState } from "react";

import { FieldError } from "@/components/field-error";
import { Chip } from "@/components/kit/chip";
import { fieldClasses, type Rubrique } from "@/components/kit/rubrique";
import { useCompanyLocale } from "@/hooks/use-me";
import { labels } from "@/lib/labels";
import { pdfPeriod, type PdfPeriod, type PdfPeriodChoice } from "@/lib/pdf-export";
import { todayIn } from "@/lib/period";

const t = labels.pdfExport;
const CHOICES: readonly PdfPeriodChoice[] = ["day", "week", "month", "custom"];

/** La période d'un document : ce mois d'abord. `period` vaut `null` tant qu'elle est fausse. */
export function usePeriodChoice() {
  const { timeZone } = useCompanyLocale();
  const [choice, setChoice] = useState<PdfPeriodChoice>("month");
  const [custom, setCustom] = useState({ from: "", to: "" });
  const period: PdfPeriod | null = pdfPeriod(choice, todayIn(timeZone), custom);
  return { period, choice, setChoice, custom, setCustom };
}

/**
 * « Quelle période ? » : aujourd'hui, cette semaine, ce mois, ou deux dates (transferts,
 * ADR 0149 ; achats, ADR 0161).
 */
export function PeriodChoice({
  state: { period, choice, setChoice, custom, setCustom },
  rubrique = "stock",
}: {
  state: ReturnType<typeof usePeriodChoice>;
  rubrique?: Rubrique;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-3">
      <span id={id} className="font-bold">
        {t.period}
      </span>
      <div role="group" aria-labelledby={id} className="flex flex-wrap gap-2">
        {CHOICES.map((value) => (
          <Chip
            key={value}
            rubrique={rubrique}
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
                className={fieldClasses(rubrique)}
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
        message={period === null && custom.from && custom.to ? t.invalidPeriod : undefined}
      />
    </div>
  );
}
