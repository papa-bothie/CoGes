import { describe, expect, it } from "vitest";

import {
  cashPeriodLabel,
  cashPeriodParams,
  dayName,
  periodAround,
  resolveCashPeriod,
  shiftCashPeriod,
} from "@/lib/cash-period";

const TODAY = "2026-12-22"; // un mardi

describe("période d'« Entrées et sorties »", () => {
  it("lit l'ancien ?day= comme un jour, et retombe sur aujourd'hui", () => {
    expect(resolveCashPeriod({ period: null, date: null, day: "2026-12-10" }, TODAY)).toMatchObject(
      { kind: "day", from: "2026-12-10", to: "2026-12-10" },
    );
    expect(resolveCashPeriod({ period: "x", date: "2027-01-01", day: null }, TODAY)).toMatchObject({
      kind: "day",
      from: TODAY,
      to: TODAY,
      isCurrent: true,
    });
  });

  it("une semaine va du lundi au dimanche, coupée à aujourd'hui", () => {
    const week = resolveCashPeriod({ period: "week", date: null, day: null }, TODAY);
    expect(week).toMatchObject({ from: "2026-12-21", to: TODAY, isCurrent: true });
    expect(periodAround("week", "2026-12-17", TODAY)).toMatchObject({
      from: "2026-12-14",
      to: "2026-12-20",
      isCurrent: false,
    });
  });

  it("un mois va du 1er au dernier jour", () => {
    expect(periodAround("month", "2026-11-09", TODAY)).toMatchObject({
      from: "2026-11-01",
      to: "2026-11-30",
    });
    expect(periodAround("month", "2026-12-05", TODAY)).toMatchObject({
      from: "2026-12-01",
      to: TODAY,
    });
  });

  it("‹ et › déplacent d'une période, jamais après aujourd'hui", () => {
    const week = periodAround("week", TODAY, TODAY);
    expect(shiftCashPeriod(week, 1, TODAY)).toBeNull();
    const before = shiftCashPeriod(week, -1, TODAY)!;
    expect(before).toMatchObject({ from: "2026-12-14", to: "2026-12-20" });
    expect(shiftCashPeriod(before, 1, TODAY)).toMatchObject({ from: "2026-12-21", to: TODAY });
    const month = periodAround("month", "2026-03-31", TODAY);
    expect(shiftCashPeriod(month, -1, TODAY)).toMatchObject({
      from: "2026-02-01",
      to: "2026-02-28",
    });
    expect(shiftCashPeriod(periodAround("day", TODAY, TODAY), -1, TODAY)).toMatchObject({
      from: "2026-12-21",
    });
  });

  it("nomme la période en mots", () => {
    expect(cashPeriodLabel(periodAround("week", "2026-12-17", TODAY), TODAY)).toBe(
      "Semaine du 14 au 20 décembre",
    );
    expect(cashPeriodLabel(periodAround("week", "2026-12-01", TODAY), TODAY)).toBe(
      "Semaine du 30 novembre au 6 décembre",
    );
    expect(cashPeriodLabel(periodAround("month", "2026-12-01", TODAY), TODAY)).toBe(
      "Décembre 2026",
    );
    expect(cashPeriodLabel(periodAround("day", TODAY, TODAY), TODAY)).toBe("Aujourd'hui");
    expect(dayName("2026-12-21", TODAY)).toBe("Hier");
    expect(dayName("2026-12-15", TODAY)).toBe("Mardi 15 décembre");
    expect(dayName("2025-12-15", TODAY)).toBe("Lundi 15 décembre 2025");
  });

  it("garde une URL courte", () => {
    expect(cashPeriodParams(periodAround("day", TODAY, TODAY), TODAY)).toEqual({});
    expect(cashPeriodParams(periodAround("week", TODAY, TODAY), TODAY)).toEqual({
      period: "week",
    });
    expect(cashPeriodParams(periodAround("month", "2026-11-03", TODAY), TODAY)).toEqual({
      period: "month",
      date: "2026-11-03",
    });
    expect(cashPeriodParams(periodAround("day", "2026-12-01", TODAY), TODAY)).toEqual({
      date: "2026-12-01",
    });
  });
});
