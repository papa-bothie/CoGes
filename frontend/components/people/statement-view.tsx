"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Printer } from "lucide-react";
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
import { A4_PAGE } from "@/app/(app)/sales/receipt-format";
import { A4MadeWith, A4ShopHeader } from "@/app/(app)/sales/receipt-parts";
import type { Schemas } from "@/lib/api/schema";

const t = labels.statement;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

const SECONDARY = cn(
  "inline-flex min-h-bouton items-center justify-center gap-2.5 rounded-bouton border-2 border-input bg-card px-5 text-[17px] font-bold text-foreground",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
);

type Kind = "customer" | "supplier";
type Statement = Schemas["CustomerStatement"] & { party: Schemas["ReceiptCustomer"] };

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
    <div className="mx-auto flex max-w-page flex-col gap-5 print:block">
      <style>{A4_PAGE}</style>
      <Link
        href={`/${kind === "customer" ? "customers" : "suppliers"}/${personId}`}
        className="inline-flex min-h-11 items-center gap-2 self-start font-bold text-foreground hover:underline print:hidden pointer-coarse:min-h-12"
      >
        <ArrowLeft className="size-[22px]" aria-hidden />
        {t.back}
      </Link>
      <h1 className="text-[28px] leading-[1.45] font-extrabold print:hidden">
        {data ? words.heading(data.party.name) : words.title}
      </h1>

      <div className="flex flex-wrap items-end gap-3 print:hidden">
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
          <button
            type="button"
            onClick={() => window.print()}
            className={cn(
              SECONDARY,
              "border-clients bg-clients text-primary-foreground hover:bg-clients/90",
            )}
          >
            <Printer className="size-[22px]" aria-hidden />
            {labels.receipt.print}
          </button>
        )}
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
        <>
          <StatementSheet kind={kind} data={data as Statement} />
          <section
            aria-label={words.heading(data.party.name)}
            className="rounded-carte border border-border bg-card p-carte print:hidden"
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
        </>
      )}
    </div>
  );
}

/**
 * Le relevé tel qu'il s'imprime (complément des ADR 0143 et 0144) : feuille A4 au modèle
 * du PDF (`statement_documents._render`), absente de l'écran. En-tête de la boutique (logo,
 * coordonnées, filet vert), titre, période, soldes au début et à la fin, la personne, le
 * tableau des mouvements (l'en-tête se répète, une ligne ne se coupe jamais), les totaux.
 * Le numéro de page vient de `@page` (`A4_PAGE`, commun avec les reçus).
 */
function StatementSheet({ kind, data }: { kind: Kind; data: Statement }) {
  const { timeZone } = useCompanyLocale();
  const s = t.sheet;
  const supplier = kind === "supplier";
  const words = supplier ? { ...t, ...t.supplier } : t;
  const currency = data.company.currency;
  const money = (value: string) => formatAmount(value, currency);
  const from = formatDate(data.period_from, timeZone);
  const to = formatDate(data.period_to, timeZone);
  const label = "text-[13px] font-bold tracking-[0.04em] text-facture-accent uppercase";
  const head = "px-2 py-2.5 text-[12px] font-bold tracking-[0.04em] uppercase";
  const cell = "px-2 py-2 align-top";
  const amount = cn(cell, "numeric text-right whitespace-nowrap");
  const row = "flex justify-between gap-4 px-3 py-1.5";
  const opening = { day: from, label: s.openingBalance, balance: money(data.opening_balance) };
  return (
    <article
      aria-label={words.heading(data.party.name)}
      data-testid="statement-sheet"
      className="papier hidden bg-recu-papier text-[14px] leading-normal text-recu-encre [print-color-adjust:exact] print:block"
    >
      <A4ShopHeader company={data.company} />
      <div className="mt-6 flex items-start justify-between gap-6">
        <section className="max-w-80 min-w-0 rounded-[10px] bg-facture-accent-clair px-4 py-3">
          <h2 className={label}>{supplier ? s.supplierPartyBox : s.partyBox}</h2>
          <div className="text-[17px] font-bold">{data.party.name}</div>
          {data.party.phone && <div>{labels.receipt.phone(data.party.phone)}</div>}
        </section>
        <div className="text-right">
          <div className="text-[34px] leading-none font-extrabold tracking-[0.04em] text-facture-accent">
            {supplier ? s.supplierTitle : s.title}
          </div>
          <dl className="mt-3 grid grid-cols-[auto_auto] justify-end gap-x-5 gap-y-0.5">
            <dt className="font-bold">{t.from}</dt>
            <dd>{from}</dd>
            <dt className="font-bold">{t.to}</dt>
            <dd>{to}</dd>
            <dt className="font-bold">{s.openingBalance}</dt>
            <dd className="numeric">{money(data.opening_balance)}</dd>
            <dt className="font-bold">{words.closing(to)}</dt>
            <dd className="font-bold numeric">{money(data.closing_balance)}</dd>
          </dl>
        </div>
      </div>

      <table className="mt-6 w-full border-collapse" aria-label={s.region}>
        <thead className="table-header-group">
          <tr className="border-y-2 border-facture-filet bg-facture-accent-clair">
            <th scope="col" className={cn(head, "text-left")}>
              {s.columns.date}
            </th>
            <th scope="col" className={cn(head, "text-left")}>
              {s.columns.operation}
            </th>
            <th scope="col" className={cn(head, "text-right")}>
              {supplier ? s.columns.supplierDebit : s.columns.debit}
            </th>
            <th scope="col" className={cn(head, "text-right")}>
              {supplier ? s.columns.supplierCredit : s.columns.credit}
            </th>
            <th scope="col" className={cn(head, "text-right")}>
              {s.columns.rest}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr className="break-inside-avoid border-b border-recu-filet">
            <td className={cn(cell, "whitespace-nowrap")}>{opening.day}</td>
            <td className={cn(cell, "font-bold")}>{opening.label}</td>
            <td className={amount} />
            <td className={amount} />
            <td className={cn(amount, "font-bold")}>{opening.balance}</td>
          </tr>
          {data.lines.map((line, index) => (
            <tr
              key={`${line.debt_id}-${line.kind}-${index}`}
              className="break-inside-avoid border-b border-recu-filet even:bg-recu-entete"
              data-testid="statement-sheet-line"
            >
              <td className={cn(cell, "whitespace-nowrap")}>{formatDate(line.at, timeZone)}</td>
              <td className={cell}>{line.label}</td>
              <td className={amount}>{line.debit !== "0.00" ? money(line.debit) : ""}</td>
              <td className={amount}>{line.credit !== "0.00" ? money(line.credit) : ""}</td>
              <td className={cn(amount, "font-bold")}>{money(line.balance)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.lines.length === 0 && <p className="mt-3 text-recu-gris">{t.empty}</p>}

      <div className="mt-4 ml-auto w-[340px] break-inside-avoid">
        <div className={row}>
          <span>{s.openingBalance}</span>
          <span className="numeric">{money(data.opening_balance)}</span>
        </div>
        <div className={row}>
          <span>{words.totalDebit}</span>
          <span className="numeric">{money(data.total_debit)}</span>
        </div>
        <div className={row}>
          <span>{words.totalCredit}</span>
          <span className="numeric">{money(data.total_credit)}</span>
        </div>
        <div className="mt-1 flex justify-between gap-4 border-y-2 border-facture-filet bg-facture-accent-clair px-3 py-2.5 text-lg font-extrabold">
          <span>{words.closing(to)}</span>
          <span className="numeric">{money(data.closing_balance)}</span>
        </div>
      </div>

      <footer className="mt-8 break-inside-avoid">
        <div className="text-lg font-extrabold">
          {supplier ? s.supplierClosingTitle : s.closingTitle}
        </div>
        {data.company.receipt_footer && (
          <div className="mt-2 whitespace-pre-line text-recu-gris">
            {data.company.receipt_footer}
          </div>
        )}
        <A4MadeWith text={s.madeWith} />
      </footer>
    </article>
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
