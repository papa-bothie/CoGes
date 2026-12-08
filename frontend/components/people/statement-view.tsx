"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { ErrorState } from "@/components/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { formatAmount, formatDate } from "@/lib/format";
import { labels } from "@/lib/labels";
import { pdfFromResponse } from "@/lib/pdf-share";
import { cn } from "@/lib/utils";
import { whatsappLink } from "@/lib/whatsapp";

import { PdfActions } from "@/app/(app)/sales/pdf-actions";

const t = labels.statement;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

const SECONDARY = cn(
  "inline-flex min-h-bouton items-center justify-center gap-2.5 rounded-bouton border-2 border-input bg-card px-5 text-[17px] font-bold text-foreground",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
);

type Kind = "customer" | "supplier";

async function load(kind: Kind, id: string, query: { from?: string; to?: string }) {
  if (kind === "customer") {
    const data = await unwrap(
      api.GET("/api/v1/analytics/customers/{customer_id}/statement", {
        params: { path: { customer_id: id }, query },
      }),
    );
    return { ...data, party: data.customer };
  }
  const data = await unwrap(
    api.GET("/api/v1/analytics/suppliers/{supplier_id}/statement", {
      params: { path: { supplier_id: id }, query },
    }),
  );
  return { ...data, party: data.supplier };
}

async function loadPdf(kind: Kind, id: string, query: { from: string; to: string }) {
  return kind === "customer"
    ? pdfFromResponse(
        await api.GET("/api/v1/analytics/customers/{customer_id}/statement/pdf", {
          params: { path: { customer_id: id }, query },
          parseAs: "blob",
        }),
        `Releve-${query.to}.pdf`,
      )
    : pdfFromResponse(
        await api.GET("/api/v1/analytics/suppliers/{supplier_id}/statement/pdf", {
          params: { path: { supplier_id: id }, query },
          parseAs: "blob",
        }),
        `Releve-fournisseur-${query.to}.pdf`,
      );
}

/**
 * Relevé de compte d'un client (prompt 47, bloc A ; ADR 0143) ou d'un fournisseur (bloc
 * E ; ADR 0144) : la période (par défaut depuis la plus ancienne facture ou livraison non
 * soldée), le solde au début, chaque mouvement daté et ce qui reste après, puis le solde à
 * la fin. Les chiffres et les libellés viennent du serveur, les mêmes que dans le PDF. Un
 * fournisseur n'a pas de partage WhatsApp : c'est un document interne.
 */
export function StatementView({ kind, personId }: { kind: Kind; personId: string }) {
  const { timeZone, currency } = useCompanyLocale();
  const [period, setPeriod] = useState<{ from: string; to: string } | null>(null);
  const words = kind === "customer" ? t : { ...t, ...t.supplier };
  const statement = useQuery({
    queryKey: queryKeys.people.statement(personId, period?.from, period?.to, kind),
    queryFn: () => load(kind, personId, period ?? {}),
    placeholderData: (previous) => previous,
  });
  const data = statement.data;
  const from = period?.from ?? data?.period_from ?? "";
  const to = period?.to ?? data?.period_to ?? "";
  const money = (value: string) => formatAmount(value, currency);
  const share =
    data && kind === "customer"
      ? t.share(
          data.party.name,
          data.company.name,
          formatDate(data.period_to, timeZone),
          money(data.closing_balance),
        )
      : undefined;

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <Link
        href={`/${kind === "customer" ? "customers" : "suppliers"}/${personId}`}
        className="inline-flex min-h-11 items-center gap-2 self-start font-bold text-foreground hover:underline pointer-coarse:min-h-12"
      >
        <ArrowLeft className="size-[22px]" aria-hidden />
        {t.back}
      </Link>
      <h1 className="text-[28px] leading-[1.45] font-extrabold">
        {data ? words.heading(data.party.name) : words.title}
      </h1>

      <div className="flex flex-wrap items-end gap-3">
        {(["from", "to"] as const).map((bound) => (
          <label key={bound} className="flex flex-col gap-1 font-semibold">
            {t[bound]}
            <input
              type="date"
              value={bound === "from" ? from : to}
              onChange={(event) => {
                const value = event.target.value;
                if (!DATE.test(value)) return;
                const other = bound === "from" ? to || value : from || value;
                setPeriod(
                  bound === "from"
                    ? { from: value, to: other < value ? value : other }
                    : { from: other > value ? value : other, to: value },
                );
              }}
              className="min-h-cible rounded-champ border-2 border-input bg-card px-3 text-foreground outline-none focus-visible:border-clients"
            />
          </label>
        ))}
        {data && (
          <PdfActions
            load={() => loadPdf(kind, personId, { from: data.period_from, to: data.period_to })}
            title={words.heading(data.party.name)}
            shareText={share}
            fallback={share ? whatsappLink(share, data.party.phone) : undefined}
            className={SECONDARY}
          />
        )}
      </div>

      {statement.isError ? (
        <ErrorState error={statement.error} onRetry={() => void statement.refetch()} />
      ) : !data ? (
        <Skeleton className="h-72 w-full rounded-carte" />
      ) : (
        <section
          aria-label={words.heading(data.party.name)}
          className="rounded-carte border border-border bg-card p-carte"
        >
          <Row
            label={t.opening(formatDate(data.period_from, timeZone))}
            balance={money(data.opening_balance)}
            strong
          />
          {data.lines.length === 0 ? (
            <p className="border-t border-filet py-4 text-muted-foreground">{t.empty}</p>
          ) : (
            <ul>
              {data.lines.map((line, index) => (
                <li key={`${line.debt_id}-${line.kind}-${index}`}>
                  <Row
                    label={line.label}
                    day={formatDate(line.at, timeZone)}
                    change={
                      line.debit !== "0.00" ? `+ ${money(line.debit)}` : `− ${money(line.credit)}`
                    }
                    debit={line.debit !== "0.00"}
                    balance={money(line.balance)}
                  />
                </li>
              ))}
            </ul>
          )}
          <dl className="mt-2 flex flex-col gap-1 border-t-2 border-filet pt-3 text-[17px]">
            <div className="flex justify-between gap-3">
              <dt>{words.totalDebit}</dt>
              <dd className="numeric">{money(data.total_debit)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt>{words.totalCredit}</dt>
              <dd className="numeric">{money(data.total_credit)}</dd>
            </div>
            <div className="flex justify-between gap-3 text-lg font-extrabold">
              <dt>{words.closing(formatDate(data.period_to, timeZone))}</dt>
              <dd className="numeric">{money(data.closing_balance)}</dd>
            </div>
          </dl>
        </section>
      )}
    </div>
  );
}

function Row({
  label,
  day,
  change,
  debit,
  balance,
  strong,
}: {
  label: string;
  day?: string;
  change?: string;
  debit?: boolean;
  balance: string;
  strong?: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 border-t border-filet py-3 first:border-t-0">
      <span className="min-w-0 flex-[1_1_200px]">
        <span className={cn("block", strong ? "font-extrabold" : "font-bold")}>{label}</span>
        {day && <span className="block text-muted-foreground">{day}</span>}
      </span>
      <span className="ml-auto text-right">
        {change && (
          <span
            className={cn(
              "block font-bold numeric",
              debit ? "text-depenses-encre" : "text-ventes-encre",
            )}
          >
            {change}
          </span>
        )}
        <span className="block numeric text-muted-foreground">
          {labels.statement.rest(balance)}
        </span>
      </span>
    </div>
  );
}
