"use client";

import { useId } from "react";

import { Chip } from "@/components/kit/chip";
import { fieldClasses } from "@/components/kit/rubrique";
import { useMe } from "@/hooks/use-me";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal } from "@/lib/decimal";
import { zonedDateTimeIso } from "@/lib/format/zoned";
import { labels } from "@/lib/labels";
import { hasFeature } from "@/lib/offres";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

export type StockCount = Schemas["StockCountRead"];
export type CountLine = Schemas["StockCountLineRead"];

const t = labels.stockCount;

/** L'offre permet de compter (Business) ; `undefined` tant que l'offre n'est pas connue. */
export function useCanCountPlan(): boolean | undefined {
  const me = useMe().data;
  return me ? hasFeature(me.plan?.features, "physical_inventory") : undefined;
}

/** « +2 sacs », « −3 pièces » : le signe toujours écrit, jamais la couleur seule. */
export function gapText(gap: string, unit: string): string {
  const sign = compareDecimal(gap, "0");
  if (sign === 0) return qtyWithUnit("0", unit);
  return `${sign === 1 ? "+" : "−"}${qtyWithUnit(gap.replace("-", ""), unit)}`;
}

export function gapInk(gap: string | null): string {
  const sign = gap === null ? 0 : compareDecimal(gap, "0");
  return sign === -1 ? "text-depenses-encre" : sign === 1 ? "text-stock-encre" : "text-foreground";
}

/** La barre « 124 articles comptés sur 310 ». */
export function CountProgress({ count }: { count: StockCount }) {
  const percent =
    count.line_count === 0 ? 0 : Math.round((count.counted_count / count.line_count) * 100);
  const text = t.progress(count.counted_count, count.line_count);
  return (
    <div className="flex flex-col gap-1.5">
      <p className="font-bold numeric" aria-live="polite">
        {text}
      </p>
      <div
        role="progressbar"
        aria-label={text}
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
        className="h-3 overflow-hidden rounded-full bg-filet"
      >
        <span className="block h-full rounded-full bg-stock" style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

export type CountMoment = { earlier: boolean; at: string };
export const NOW: CountMoment = { earlier: false, at: "" };

/** L'heure du comptage pour l'API : rien pour « à l'instant », `null` si elle manque. */
export function momentIso(moment: CountMoment, timeZone: string): string | null | undefined {
  return moment.earlier ? zonedDateTimeIso(moment.at, timeZone) : undefined;
}

/** « Quand avez-vous compté ? » : à l'instant, ou plus tôt avec le jour et l'heure. */
export function MomentField({
  value,
  onChange,
}: {
  value: CountMoment;
  onChange: (next: CountMoment) => void;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-2.5">
      <p id={`${id}-label`} className="font-bold">
        {t.sheet.when}
      </p>
      <div role="group" aria-labelledby={`${id}-label`} className="flex flex-wrap gap-2.5">
        <Chip rubrique="stock" selected={!value.earlier} onClick={() => onChange(NOW)}>
          {t.sheet.now}
        </Chip>
        <Chip
          rubrique="stock"
          selected={value.earlier}
          onClick={() => onChange({ ...value, earlier: true })}
        >
          {t.sheet.earlier}
        </Chip>
      </div>
      {value.earlier && (
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${id}-at`} className="font-bold">
            {t.sheet.whenLabel}
          </label>
          <input
            id={`${id}-at`}
            type="datetime-local"
            value={value.at}
            onChange={(event) => onChange({ earlier: true, at: event.target.value })}
            aria-describedby={`${id}-hint`}
            className={cn(fieldClasses("stock"), "min-h-12 w-full px-4 text-corps sm:w-72")}
          />
          <p id={`${id}-hint`} className="text-encre-2">
            {t.sheet.whenHint}
          </p>
        </div>
      )}
    </div>
  );
}
