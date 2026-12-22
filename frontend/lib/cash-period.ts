/**
 * Période d'« Entrées et sorties » (prompt 51, bloc P, ADR 0151) : un jour, une semaine
 * (lundi à dimanche) ou un mois, autour d'une date, dans le fuseau de la boutique. La fin
 * ne dépasse jamais aujourd'hui, et « › » ne mène jamais après aujourd'hui.
 *
 * Dans l'URL : `?period=week&date=2026-12-15` ; l'ancien `?day=2026-12-15` reste lu (un
 * jour). `from` est déjà pris par le lien de retour (ADR 0082) : il n'est pas utilisé ici.
 */
import { addDays } from "@/lib/period";

export const CASH_PERIODS = ["day", "week", "month"] as const;
export type CashPeriodKind = (typeof CASH_PERIODS)[number];

export type CashPeriod = {
  kind: CashPeriodKind;
  /** Date de référence (celle de l'URL, ramenée à aujourd'hui au plus). */
  date: string;
  from: string;
  to: string;
  /** Vrai si « › » ne mène plus nulle part (la période contient aujourd'hui). */
  isCurrent: boolean;
};

const DAY = /^\d{4}-\d{2}-\d{2}$/;

function isKind(value: string | null): value is CashPeriodKind {
  return value !== null && (CASH_PERIODS as readonly string[]).includes(value);
}

function monday(day: string): string {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay(); // 0 = dimanche
  return addDays(day, -((weekday + 6) % 7));
}

function lastOfMonth(day: string): string {
  const [y, m] = day.split("-").map(Number);
  return new Date(Date.UTC(y!, m!, 0)).toISOString().slice(0, 10);
}

function bounds(kind: CashPeriodKind, date: string): { from: string; to: string } {
  if (kind === "week") {
    const from = monday(date);
    return { from, to: addDays(from, 6) };
  }
  if (kind === "month") return { from: `${date.slice(0, 8)}01`, to: lastOfMonth(date) };
  return { from: date, to: date };
}

/** La période voulue par l'URL ; tout ce qui est mal formé retombe sur aujourd'hui. */
export function resolveCashPeriod(
  params: { period: string | null; date: string | null; day: string | null },
  today: string,
): CashPeriod {
  const kind: CashPeriodKind = isKind(params.period) ? params.period : "day";
  const asked = params.date ?? params.day;
  const date = asked && DAY.test(asked) && asked <= today ? asked : today;
  return periodAround(kind, date, today);
}

export function periodAround(kind: CashPeriodKind, date: string, today: string): CashPeriod {
  const { from, to } = bounds(kind, date);
  return {
    kind,
    date,
    from,
    to: to > today ? today : to,
    isCurrent: to >= today,
  };
}

/** La période d'avant (‹) ou d'après (›) ; `null` après aujourd'hui. */
export function shiftCashPeriod(
  period: CashPeriod,
  direction: -1 | 1,
  today: string,
): CashPeriod | null {
  if (direction === 1 && period.isCurrent) return null;
  const { from } = bounds(period.kind, period.date);
  let date: string;
  if (period.kind === "day") date = addDays(from, direction);
  else if (period.kind === "week") date = addDays(from, 7 * direction);
  else {
    const [y, m] = from.split("-").map(Number);
    date = new Date(Date.UTC(y!, m! - 1 + direction, 1)).toISOString().slice(0, 10);
  }
  return periodAround(period.kind, date > today ? today : date, today);
}

/** Les paramètres d'URL de la période (vides pour aujourd'hui, la page par défaut). */
export function cashPeriodParams(period: CashPeriod, today: string): Record<string, string> {
  if (period.kind === "day" && period.date === today) return {};
  if (period.kind === "day") return { date: period.date };
  return period.isCurrent ? { period: period.kind } : { period: period.kind, date: period.date };
}

const MONTH = new Intl.DateTimeFormat("fr-FR", { month: "long", timeZone: "UTC" });
const DAY_MONTH = new Intl.DateTimeFormat("fr-FR", {
  day: "numeric",
  month: "long",
  timeZone: "UTC",
});
const WEEKDAY = new Intl.DateTimeFormat("fr-FR", {
  weekday: "long",
  day: "numeric",
  month: "long",
  timeZone: "UTC",
});

function at(day: string): Date {
  return new Date(`${day}T00:00:00Z`);
}

function capitalize(text: string): string {
  return text.charAt(0).toLocaleUpperCase("fr-FR") + text.slice(1);
}

/** Le nom d'un jour : « Aujourd'hui », « Hier », sinon « Lundi 15 décembre ». */
export function dayName(day: string, today: string): string {
  if (day === today) return "Aujourd'hui";
  if (day === addDays(today, -1)) return "Hier";
  const name = capitalize(WEEKDAY.format(at(day)));
  return day.slice(0, 4) === today.slice(0, 4) ? name : `${name} ${day.slice(0, 4)}`;
}

/** « Semaine du 15 au 21 décembre », « Décembre 2026 », « Aujourd'hui ». */
export function cashPeriodLabel(period: CashPeriod, today: string): string {
  if (period.kind === "day") return dayName(period.date, today);
  if (period.kind === "month") {
    return `${capitalize(MONTH.format(at(period.from)))} ${period.from.slice(0, 4)}`;
  }
  const { from, to } = bounds("week", period.date);
  const sameMonth = from.slice(0, 7) === to.slice(0, 7);
  const start = sameMonth ? String(Number(from.slice(8))) : DAY_MONTH.format(at(from));
  const startText = start === "1" ? "1er" : start.replace(/^1 /, "1er ");
  const end = DAY_MONTH.format(at(to)).replace(/^1 /, "1er ");
  return `Semaine du ${startText} au ${end}`;
}
