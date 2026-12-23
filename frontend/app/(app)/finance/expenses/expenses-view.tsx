"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { ExpenseForm } from "@/components/finance/expense-form";
import { KitCard } from "@/components/kit/kit-card";
import { PaymentMethodIcon } from "@/components/kit/payment-method-icon";
import { SecondaryAction, SecondaryLink } from "@/components/kit/secondary-action";
import { AccountantExports } from "@/components/pdf-export";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { Can } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount, formatDayMonth } from "@/lib/format";
import { labels } from "@/lib/labels";
import { MINUS } from "@/lib/money";
import { wholeUnits } from "@/lib/payment-amount";
import { addDays, todayIn } from "@/lib/period";

import { ExpenseCategoriesDialog } from "../expense-categories-dialog";

const t = labels.moneyScreens.expensesScreen;

/** « Aujourd'hui », « Hier », sinon « 3 octobre ». */
function dayText(day: string, today: string): string {
  if (day === today) return labels.payment.today;
  if (day === addDays(today, -1)) return labels.payment.yesterday;
  return formatDayMonth(day);
}

/**
 * Dépenses, maquette v2 (écran 20) : à gauche « Nouvelle dépense » (le formulaire partagé du
 * prompt 51, bloc D, ADR 0151) ; à droite ce mois-ci par type et les dernières dépenses,
 * avec leur note. L'écran ne change ni de place ni de contenu.
 */
export function ExpensesView() {
  const { currency, timeZone } = useCompanyLocale();
  const [managing, setManaging] = useState(false);
  const [picked, setPicked] = useState<Schemas["ExpenseCategoryRead"] | null>(null);
  const today = todayIn(timeZone);

  const categories = useQuery({
    queryKey: queryKeys.expenseCategories.all,
    queryFn: () =>
      unwrap(api.GET("/api/v1/expense-categories", { params: { query: { page_size: 100 } } })),
  });
  const summary = useQuery({
    queryKey: queryKeys.analytics.expenses,
    queryFn: () => unwrap(api.GET("/api/v1/analytics/expenses-summary")),
  });

  if (categories.isError) {
    return <ErrorState error={categories.error} onRetry={() => void categories.refetch()} />;
  }

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/finance", label: labels.moneyScreens.title }} />
      <div>
        <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.title}</h1>
        <p className="text-lg text-muted-foreground">
          {t.thisMonth}{" "}
          <strong className="font-extrabold numeric text-depenses-encre">
            {summary.data ? formatAmount(summary.data.total, currency) : "…"}
          </strong>
        </p>
      </div>

      <div className="flex flex-wrap items-start gap-5">
        <KitCard
          title={t.newExpense}
          className="flex w-full min-w-0 flex-col max-sm:p-4 sm:max-w-[560px] sm:flex-[1_1_460px]"
        >
          <ExpenseForm withDraft picked={picked} />
          <div className="mt-4 flex flex-wrap gap-x-5">
            <Can permission="expenses:create">
              <SecondaryAction onClick={() => setManaging(true)}>{t.manageTypes}</SecondaryAction>
            </Can>
            <SecondaryLink href="/finance/expenses/all">{t.allExpenses}</SecondaryLink>
          </div>
        </KitCard>

        <KitCard title={t.byType} className="flex min-w-0 flex-[1_1_340px] flex-col">
          {summary.isError ? (
            <ErrorState error={summary.error} onRetry={() => void summary.refetch()} />
          ) : !summary.data ? (
            <Skeleton className="h-80 w-full" />
          ) : (
            <MonthSummary data={summary.data} currency={currency} today={today} />
          )}
        </KitCard>
      </div>

      <ExpenseCategoriesDialog
        open={managing}
        onOpenChange={setManaging}
        categories={categories.data?.items ?? []}
        onCreated={setPicked}
      />
      <AccountantExports kinds={["expenses"]} rubrique="depenses" />
    </div>
  );
}

function MonthSummary({
  data,
  currency,
  today,
}: {
  data: Schemas["ExpensesSummary"];
  currency: string;
  today: string;
}) {
  const largest = data.by_category.reduce(
    (max, row) => (wholeUnits(row.total) > max ? wholeUnits(row.total) : max),
    1n,
  );
  return (
    <>
      {data.by_category.length === 0 ? (
        <p className="text-muted-foreground">{t.noneYet}</p>
      ) : (
        <ul className="flex flex-col gap-3.5">
          {data.by_category.map((row) => (
            <li key={row.category_id}>
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-bold">{row.name}</span>
                <span className="font-extrabold numeric">{formatAmount(row.total, currency)}</span>
              </div>
              <div aria-hidden className="mt-1.5 h-3 rounded-full bg-depenses-teinte">
                <div
                  className="h-3 rounded-full bg-depenses/80"
                  style={{
                    width: `${Math.max(2, Number((wholeUnits(row.total) * 100n) / largest))}%`,
                  }}
                />
              </div>
            </li>
          ))}
        </ul>
      )}
      <h2 className="mt-[22px] border-b border-filet pb-2 text-titre-carte">{t.latest}</h2>
      <ul>
        {data.recent.map((row) => (
          <li
            key={row.expense_id}
            className="flex items-center justify-between gap-3 border-b border-filet py-3"
          >
            <span className="min-w-0">
              <span className="block truncate font-bold">{row.category_name}</span>
              {row.note && <span className="block truncate">{row.note}</span>}
              <span className="flex items-center gap-1.5 text-muted-foreground">
                {row.method && <PaymentMethodIcon method={row.method} size={20} />}
                {t.latestLine(
                  dayText(row.spent_at, today),
                  row.method
                    ? (labels.paymentMethods[row.method as keyof typeof labels.paymentMethods] ??
                        row.method)
                    : t.notPaid,
                )}
              </span>
            </span>
            <span className="font-extrabold numeric text-depenses-encre">
              {MINUS}
              {formatAmount(row.amount, currency)}
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}
