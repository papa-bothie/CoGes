"use client";

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownLeft,
  ArrowUpRight,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Undo2,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { PaymentMethodIcon } from "@/components/kit/payment-method-icon";
import { BackLink, keepFrom } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { Chip } from "@/components/kit/chip";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { useTableParams } from "@/hooks/use-table-params";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { MONEY_KEYS, queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount } from "@/lib/format";
import { labels } from "@/lib/labels";
import { cashLineDetail, cashLineText, isNegative, netAmount, signedAmount } from "@/lib/money";
import {
  CASH_PERIODS,
  type CashPeriod,
  cashPeriodLabel,
  cashPeriodParams,
  dayName,
  periodAround,
  resolveCashPeriod,
  shiftCashPeriod,
} from "@/lib/cash-period";
import { todayIn } from "@/lib/period";
import { cn } from "@/lib/utils";
import { AccountantExports } from "@/components/pdf-export";

type Line = Schemas["CashJournalLine"];
type Journal = Schemas["CashJournal"];
const t = labels.moneyScreens.cash;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
/** Lignes par page : une semaine chargée en compte des centaines. */
const PAGE = 50;

/**
 * Entrées et sorties d'un jour, d'une semaine ou d'un mois (maquette v2, écrans 21 et 21b ;
 * prompt 51, bloc P, ADR 0151) : les totaux de la période, le net par moyen, puis chaque
 * ligne en mots, groupée par jour avec le total du jour. « ‹ » et « › » passent à la
 * période d'avant ou d'après, jamais après aujourd'hui. « Annuler » demande la raison en
 * boutons puis ajoute une ligne inverse (contre-écriture, ADR 0038) : rien n'est effacé.
 */
export function CashView() {
  const { currency, timeZone } = useCompanyLocale();
  const table = useTableParams();
  const today = todayIn(timeZone);
  const period = resolveCashPeriod(
    { period: table.get("period"), date: table.get("date"), day: table.get("day") },
    today,
  );
  const [choosing, setChoosing] = useState(false);
  const label = cashPeriodLabel(period, today);

  const cash = useInfiniteQuery({
    queryKey: queryKeys.analytics.cash(period.from, period.to),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/analytics/cash", {
          params: {
            query: { from: period.from, to: period.to, page: pageParam, page_size: PAGE },
          },
        }),
      ),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.truncated ? last.page + 1 : undefined),
  });

  const back = table.get("from");
  const go = (next: CashPeriod) => table.replaceAll(keepFrom(cashPeriodParams(next, today), back));
  const before = shiftCashPeriod(period, -1, today);
  const after = shiftCashPeriod(period, 1, today);
  const pages = cash.data?.pages ?? [];
  const first = pages[0];
  const shown = pages.reduce((count, page) => count + page.lines.length, 0);

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/finance", label: labels.moneyScreens.title }} />
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
        <div role="group" aria-label={t.periodGroup} className="flex flex-wrap gap-2">
          {CASH_PERIODS.map((kind) => (
            <Chip
              key={kind}
              rubrique="argent"
              tone="plein"
              selected={period.kind === kind}
              aria-pressed={period.kind === kind}
              onClick={() => go(periodAround(kind, period.date, today))}
            >
              {t.periods[kind]}
            </Chip>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2.5">
        <button
          type="button"
          aria-label={t.previous[period.kind]}
          disabled={!before}
          onClick={() => before && go(before)}
          className={ARROW}
        >
          <ChevronLeft className="size-6" aria-hidden />
        </button>
        <p aria-live="polite" className="min-w-0 flex-1 text-center text-[19px] font-extrabold">
          {label}
        </p>
        <button
          type="button"
          aria-label={t.next[period.kind]}
          disabled={!after}
          onClick={() => after && go(after)}
          className={ARROW}
        >
          <ChevronRight className="size-6" aria-hidden />
        </button>
        <SecondaryAction aria-expanded={choosing} onClick={() => setChoosing((on) => !on)}>
          <CalendarDays className="size-5" aria-hidden />
          {t.chooseDate}
        </SecondaryAction>
      </div>
      {choosing && (
        <label className="flex flex-col items-end gap-1 self-end font-semibold">
          {t.date}
          <input
            type="date"
            value={period.date}
            max={today}
            onChange={(event) => {
              const value = event.target.value;
              if (DATE.test(value) && value <= today) go(periodAround(period.kind, value, today));
            }}
            className="min-h-cible rounded-champ border-2 border-input bg-card px-3 text-foreground outline-none focus-visible:border-argent"
          />
        </label>
      )}

      {cash.isError ? (
        <ErrorState error={cash.error} onRetry={() => void cash.refetch()} />
      ) : !first ? (
        <Skeleton className="h-[560px] w-full rounded-carte" />
      ) : (
        <CashBody
          data={first}
          lines={pages.flatMap((page) => page.lines)}
          grouped={period.kind !== "day"}
          today={today}
          currency={currency}
          timeZone={timeZone}
          more={
            cash.hasNextPage
              ? {
                  count: Math.min(PAGE, first.total_lines - shown),
                  loading: cash.isFetchingNextPage,
                  load: () => void cash.fetchNextPage(),
                }
              : null
          }
        />
      )}

      <p className="text-muted-foreground">{t.footer}</p>
      <AccountantExports
        kinds={["cash"]}
        period={{ from: period.from, to: period.to }}
        periodLabel={label}
      />
    </div>
  );
}

const ARROW =
  "flex size-[52px] shrink-0 items-center justify-center rounded-champ border-2 border-input bg-card outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-40";

/** Le jour local d'une ligne, dans le fuseau de la boutique. */
function localDay(at: string, timeZone: string): string {
  return todayIn(timeZone, new Date(at));
}

function CashBody({
  data,
  lines,
  grouped,
  today,
  currency,
  timeZone,
  more,
}: {
  data: Journal;
  lines: Line[];
  grouped: boolean;
  today: string;
  currency: string;
  timeZone: string;
  more: { count: number; loading: boolean; load: () => void } | null;
}) {
  const canCancel = usePermission("payments:cancel");
  const totals = new Map(data.days.map((day) => [day.day, day]));
  const groups: { day: string; lines: Line[] }[] = [];
  for (const line of lines) {
    const day = localDay(line.paid_at, timeZone);
    const last = groups.at(-1);
    if (last && last.day === day) last.lines.push(line);
    else groups.push({ day, lines: [line] });
  }
  const row = (line: Line) => (
    <CashRow
      key={line.payment_id}
      line={line}
      currency={currency}
      timeZone={timeZone}
      canCancel={canCancel}
    />
  );
  return (
    <>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3">
        <Total label={t.in} value={formatAmount(data.cash_in, currency)} tone="in" />
        <Total label={t.out} value={formatAmount(data.cash_out, currency)} tone="out" />
        <Total label={t.difference} value={signedAmount(data.net_cash, currency)} tone="net" />
      </div>

      {data.by_method.length > 0 && (
        <section className="rounded-carte border border-border bg-card p-5">
          <h2 className="mb-3 text-[17px] font-bold">{t.byMethod}</h2>
          <ul className="grid grid-cols-[repeat(auto-fit,minmax(180px,1fr))] gap-2.5">
            {data.by_method.map((method) => (
              <li key={method.method} className="rounded-champ bg-voile px-3.5 py-3">
                <span className="flex items-center gap-2 font-semibold">
                  <PaymentMethodIcon method={method.method} size={24} />
                  {labels.paymentMethods[method.method as keyof typeof labels.paymentMethods] ??
                    method.method}
                </span>
                <span className="text-[22px] font-extrabold numeric">
                  {netAmount(method.net, currency)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="rounded-carte border border-border bg-card px-5 py-3">
        {lines.length === 0 ? (
          <p className="py-4 text-muted-foreground">{grouped ? t.emptyPeriod : t.empty}</p>
        ) : grouped ? (
          groups.map((group) => {
            const total = totals.get(group.day);
            const name = dayName(group.day, today);
            return (
              <div key={group.day} className="border-b border-filet py-2 last:border-b-0">
                <h2 className="flex flex-wrap items-baseline justify-between gap-2 pt-2 font-extrabold">
                  <span>{name}</span>
                  <span className="numeric text-encre-2">
                    {t.dayTotal(
                      formatAmount(total?.cash_in ?? "0", currency),
                      formatAmount(total?.cash_out ?? "0", currency),
                    )}
                  </span>
                </h2>
                <ul aria-label={t.listOf(name)}>{group.lines.map(row)}</ul>
              </div>
            );
          })
        ) : (
          <ul aria-label={t.list}>{lines.map(row)}</ul>
        )}
        {more && (
          <button
            type="button"
            disabled={more.loading}
            onClick={more.load}
            className="my-2 flex min-h-cible w-full items-center justify-center gap-2 rounded-champ border-2 border-input bg-card font-bold outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {more.loading && <Loader2 className="size-5 animate-spin" aria-hidden />}
            {t.more(more.count)}
          </button>
        )}
      </section>
    </>
  );
}

function Total({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone: "in" | "out" | "net";
}) {
  return (
    <div
      className={cn(
        "rounded-[20px] px-[18px] py-4",
        tone === "in" && "bg-ventes-teinte",
        tone === "out" && "bg-stock-teinte",
        tone === "net" && "bg-argent text-primary-foreground",
      )}
    >
      <p className="font-semibold">{label}</p>
      <p
        className={cn(
          "text-[28px] font-extrabold numeric",
          tone === "in" && "text-marque",
          tone === "out" && "text-stock-encre",
        )}
      >
        {value}
      </p>
    </div>
  );
}

function CashRow({
  line,
  currency,
  timeZone,
  canCancel,
}: {
  line: Line;
  currency: string;
  timeZone: string;
  canCancel: boolean;
}) {
  const queryClient = useQueryClient();
  const idempotency = useIdempotencyKey();
  const [asking, setAsking] = useState(false);
  const out = isNegative(line.signed_amount);
  const cancellable = canCancel && !line.cancelled && !line.is_reversal && line.method !== "offset";

  const cancel = useMutation({
    meta: { toastError: false },
    mutationFn: (reason: string) =>
      unwrap(
        api.POST("/api/v1/payments/{payment_id}/cancel", {
          params: { path: { payment_id: line.payment_id } },
          body: { reason },
          headers: idempotency.headers,
        }),
      ),
    onSuccess: () => {
      idempotency.renew();
      setAsking(false);
      for (const key of MONEY_KEYS) void queryClient.invalidateQueries({ queryKey: key });
      toast.success(t.cancelledToast);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  const Icon = line.is_reversal ? Undo2 : out ? ArrowUpRight : ArrowDownLeft;
  return (
    <li className="border-b border-filet py-3.5 last:border-b-0">
      {/* Une ligne annulée se dit en mots, barrée et en encre secondaire ; seule la pastille
          décorative pâlit (une opacité sur le texte le passait sous 4,5:1). */}
      <div className="flex items-center gap-3.5">
        <span
          aria-hidden
          className={cn(
            "flex size-11 shrink-0 items-center justify-center rounded-[14px]",
            line.cancelled && "opacity-55",
            line.is_reversal
              ? "bg-voile text-encre-2"
              : out
                ? "bg-stock-teinte text-stock-encre"
                : "bg-ventes-teinte text-marque",
          )}
        >
          <Icon className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className={cn("font-bold", line.cancelled && "text-encre-2 line-through")}>
            {cashLineText(line)}
          </p>
          {line.correction && (
            <span className="mt-1 inline-block rounded-full bg-ventes-teinte px-2.5 py-0.5 text-sm font-bold text-ventes-encre">
              {t.correction}
            </span>
          )}
          <p className="flex items-center gap-1.5 text-muted-foreground">
            <PaymentMethodIcon method={line.method} size={20} />
            {cashLineDetail(line, timeZone)}
          </p>
        </div>
        <span
          className={cn(
            "text-lg font-extrabold numeric whitespace-nowrap",
            line.cancelled && "line-through",
            line.is_reversal || line.cancelled
              ? "text-encre-2"
              : out
                ? "text-stock-encre"
                : "text-marque",
          )}
        >
          {signedAmount(line.signed_amount, currency)}
        </span>
        {line.cancelled ? (
          <span className="rounded-full bg-voile px-3 py-1.5 text-sm font-bold text-encre-2">
            {t.cancelled}
          </span>
        ) : (
          cancellable &&
          !asking && (
            <button
              type="button"
              onClick={() => setAsking(true)}
              className="min-h-[52px] rounded-champ border-2 border-depenses/25 bg-card px-4 font-bold text-depenses-encre outline-none hover:bg-depenses-teinte focus-visible:ring-3 focus-visible:ring-ring/50"
            >
              {t.cancel}
            </button>
          )
        )}
      </div>
      {asking && (
        <div
          role="group"
          aria-label={t.why}
          className="mt-3 flex flex-wrap items-center gap-2 pl-0 sm:pl-[58px]"
        >
          <span className="font-bold text-depenses-encre">{t.why}</span>
          {t.reasons.map((reason) => (
            <button
              key={reason}
              type="button"
              disabled={cancel.isPending}
              onClick={() => cancel.mutate(reason)}
              className="min-h-[50px] rounded-[14px] border-2 border-input bg-card px-4 text-[15px] font-bold outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50"
            >
              {reason}
            </button>
          ))}
          <SecondaryAction onClick={() => setAsking(false)}>{t.keep}</SecondaryAction>
          {cancel.isPending && <Loader2 className="size-5 animate-spin" aria-hidden />}
        </div>
      )}
    </li>
  );
}
