"use client";

import { ArrowLeft, Printer } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { ErrorState } from "@/components/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import type { Schemas } from "@/lib/api/schema";
import {
  formatAmount,
  formatDate,
  formatDateLong,
  formatDateTime,
  formatFigure,
} from "@/lib/format";
import { labels } from "@/lib/labels";
import type { SharedPdf } from "@/lib/pdf-share";
import { cn } from "@/lib/utils";

import { PdfActions } from "../sales/pdf-actions";
import {
  FormatChoice,
  printPage,
  type ReceiptFormat,
  useReceiptFormat,
} from "../sales/receipt-format";
import {
  A4MadeWith,
  A4ShopHeader,
  CancelledStamp,
  ReceiptRow,
  TicketHeader,
} from "../sales/receipt-parts";

const r = labels.receipt;
const a = labels.receipt.settlementA4;

const BUTTON = cn(
  "inline-flex min-h-bouton items-center justify-center gap-2.5 rounded-bouton px-5 text-[17px] font-bold",
  "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
);
const SECONDARY = cn(BUTTON, "border-2 border-input bg-card text-foreground hover:bg-voile");

/** Une facture (reçu) ou une livraison (pièce) réglée, montants figés par le serveur. */
export type SettlementDocLine = {
  key: string;
  /** « Facture n° 42 », « Livraison », « Dette »… */
  title: string;
  /** Les articles d'une livraison, sinon rien. */
  detail: string | null;
  day: string | null;
  principal: string;
  paidBefore: string;
  paidNow: string;
  balanceAfter: string;
};

/**
 * Ce que le reçu d'un client (ADR 0142) et la pièce d'un fournisseur (ADR 0144) ont en
 * commun, avec leurs mots : un seul gabarit pour les deux, à l'écran comme dans le PDF
 * (`receipt_documents._Doc`).
 */
export type SettlementDoc = {
  company: Schemas["ReceiptCompany"];
  /** « RG-000012 », « PF-000003 ». */
  number: string;
  /** « Reçu n° 12 » : nom de l'article et titre de la page. */
  title: string;
  at: string;
  cancelled: boolean;
  words: {
    heading: string;
    cancelled: string;
    party: (name: string) => string;
    by: (name: string) => string;
    total: string;
    balance: string;
    a4Title: string;
    numberLabel: string;
    partyBox: string;
    firstColumn: string;
    linesRegion: string;
    amountLabel: string;
    balanceLabel: string;
    closing: string;
    madeWith: string;
  };
  party: { name: string; phone: string | null };
  by: string | null;
  lines: SettlementDocLine[];
  parts: Schemas["SettlementReceiptPart"][];
  amount: string;
  balanceAfter: string;
};

/**
 * Page d'un reçu de règlement ou d'une pièce de paiement (correctif des blocs R et E) :
 * retour à la fiche, choix « Petit ticket / A4 » (Réglages par défaut, `?format=` sinon),
 * impression au format choisi (`@page` commun avec le reçu d'une vente), PDF au même
 * format, puis l'aperçu : ticket 80 mm ou feuille A4 au modèle de la facture.
 */
export function SettlementDocumentPage({
  doc,
  error,
  onRetry,
  back,
  accent,
  loadPdf,
  shareText,
  fallback,
}: {
  doc: SettlementDoc | undefined;
  error: unknown;
  onRetry: () => void;
  back: { href: string; label: string } | null;
  /** Classes du bouton « Imprimer » et du format choisi : la couleur de la rubrique. */
  accent: { button: string; pressed: string };
  loadPdf: (format: ReceiptFormat) => Promise<SharedPdf>;
  shareText?: string;
  fallback?: string;
}) {
  const { format, setFormat } = useReceiptFormat();
  return (
    <div className="mx-auto flex max-w-page flex-col gap-[18px]">
      <style>{printPage(format)}</style>
      <div className="flex flex-wrap items-center gap-3 print:hidden">
        {back && (
          <Link href={back.href} className={SECONDARY}>
            <ArrowLeft className="size-[22px]" aria-hidden />
            {back.label}
          </Link>
        )}
        <h1 className="flex-[1_1_240px] text-[28px] leading-[1.45] font-extrabold">
          {doc ? doc.title : " "}
        </h1>
      </div>

      <div className="flex flex-wrap items-center gap-2.5 rounded-carte border border-border bg-card p-3.5 print:hidden">
        <FormatChoice
          format={format}
          onChange={setFormat}
          a4Label={a.format}
          active={accent.pressed}
        />
        <div className="ml-auto flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => window.print()}
            disabled={!doc}
            className={cn(BUTTON, accent.button)}
          >
            <Printer className="size-[22px]" aria-hidden />
            {r.print}
          </button>
          {doc && (
            <PdfActions
              load={() => loadPdf(format)}
              title={doc.title}
              shareText={shareText}
              fallback={fallback}
              className={SECONDARY}
            />
          )}
        </div>
      </div>

      <div className="flex justify-center overflow-x-auto rounded-carte bg-recu-fond px-4 py-8 print:block print:bg-transparent print:p-0">
        {error ? (
          <ErrorState error={error} onRetry={onRetry} />
        ) : !doc ? (
          <Skeleton className="h-[420px] w-[302px]" />
        ) : format === "ticket" ? (
          <SettlementTicket doc={doc} />
        ) : (
          <SettlementA4 doc={doc} />
        )}
      </div>
    </div>
  );
}

function partName(part: Schemas["SettlementReceiptPart"]): string {
  const name = labels.paymentMethods[part.method];
  return part.cancelled ? labels.receipt.settlement.partCancelled(name) : name;
}

/** Petit ticket 80 mm en chasse fixe, noir et blanc (ADR 0142). */
function SettlementTicket({ doc }: { doc: SettlementDoc }) {
  const { timeZone } = useCompanyLocale();
  const currency = doc.company.currency;
  const s = labels.receipt.settlement;
  const dash = <div className="my-2 border-t border-dashed border-recu-encre/70" />;
  return (
    <article
      aria-label={doc.title}
      className="w-[302px] bg-recu-papier px-4 pt-[18px] pb-6 font-receipt text-[13px] leading-normal text-recu-encre shadow-[0_2px_10px_var(--color-recu-ombre)] print:w-auto print:p-0 print:shadow-none"
    >
      <TicketHeader company={doc.company} />
      {doc.cancelled && (
        <div className="mt-2 text-center text-base font-bold">{doc.words.cancelled}</div>
      )}
      {dash}
      <div className="text-center font-bold">{doc.words.heading}</div>
      <ReceiptRow left={doc.number} right={formatDateTime(doc.at, timeZone)} />
      <div>{doc.words.party(doc.party.name)}</div>
      {doc.by && <div>{doc.words.by(doc.by)}</div>}
      {dash}
      {doc.lines.map((line) => (
        <div key={line.key} className="mb-1.5">
          <div className="font-bold">
            {line.title}
            {line.day ? s.of(formatDate(line.day, timeZone)) : ""}
          </div>
          {line.detail && <div>{line.detail}</div>}
          <ReceiptRow left={`  ${s.principal}`} right={formatFigure(line.principal, currency)} />
          <ReceiptRow left={`  ${s.paidBefore}`} right={formatFigure(line.paidBefore, currency)} />
          <ReceiptRow
            className="font-bold"
            left={`  ${s.paidNow}`}
            right={formatFigure(line.paidNow, currency)}
          />
          <ReceiptRow left={`  ${s.rest}`} right={formatFigure(line.balanceAfter, currency)} />
        </div>
      ))}
      {dash}
      {doc.parts.map((part) => (
        <ReceiptRow
          key={part.method}
          left={partName(part)}
          right={formatAmount(part.amount, currency)}
        />
      ))}
      <ReceiptRow
        className="text-base font-bold"
        left={doc.words.total}
        right={formatAmount(doc.amount, currency)}
      />
      <ReceiptRow
        className="font-bold"
        left={doc.words.balance}
        right={formatAmount(doc.balanceAfter, currency)}
      />
      {dash}
      {doc.company.receipt_footer && (
        <div className="text-center whitespace-pre-line">{doc.company.receipt_footer}</div>
      )}
      <div className="mt-2 text-center text-[11px]">{r.madeWith}</div>
    </article>
  );
}

function Cell({ children, className }: { children: ReactNode; className?: string }) {
  return <td className={cn("px-2 py-3 align-top sm:px-3", className)}>{children}</td>;
}

/**
 * Feuille A4 au modèle de la facture (`docs/design/references/modele-facture.jpg`, ADR
 * 0112 et 0130) : en-tête de la boutique, grand titre et numéro, la personne, le tableau
 * des factures ou des livraisons réglées (l'en-tête se répète, une ligne ne se coupe
 * jamais), les moyens de paiement, le montant réglé et le reste, tampon « ANNULÉ ». Le
 * numéro de page vient de `@page` (A4_PAGE). Mêmes jetons `facture-*` et `recu-*` que la
 * facture ; le PDF du serveur suit la même mise en page (`receipt_documents._render_a4`).
 */
function SettlementA4({ doc }: { doc: SettlementDoc }) {
  const { timeZone } = useCompanyLocale();
  const { company, words } = doc;
  const currency = company.currency;
  const label = "text-[13px] font-bold tracking-[0.04em] text-facture-accent uppercase";
  const head = "px-2 py-3 text-[13px] font-bold tracking-[0.04em] uppercase sm:px-3";
  const amount = "numeric text-right whitespace-nowrap";
  const row = "flex justify-between gap-4 px-3 py-1.5";
  const time = new Intl.DateTimeFormat("fr-FR", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(doc.at));
  return (
    <article
      aria-label={doc.title}
      className="papier relative box-border w-[794px] max-w-full bg-recu-papier px-5 pt-8 pb-10 text-[15px] leading-normal text-recu-encre shadow-[0_2px_10px_var(--color-recu-ombre)] [print-color-adjust:exact] sm:px-14 sm:pt-12 sm:pb-12 print:w-auto print:p-0 print:shadow-none"
    >
      <A4ShopHeader company={company} />

      <div className="mt-7 flex flex-wrap items-start justify-between gap-6">
        <section
          aria-labelledby="reglement-personne"
          className="max-w-96 min-w-0 rounded-[10px] bg-facture-accent-clair px-4 py-3"
        >
          <h2 id="reglement-personne" className={label}>
            {words.partyBox}
          </h2>
          <div className="text-[17px] font-bold">{doc.party.name}</div>
          {doc.party.phone && <div>{r.phone(doc.party.phone)}</div>}
        </section>
        <div className="text-right">
          <div className="text-[36px] leading-none font-extrabold tracking-[0.04em] text-facture-accent sm:text-[44px]">
            {words.a4Title}
          </div>
          <dl className="mt-3 grid grid-cols-[auto_auto] justify-end gap-x-5 gap-y-0.5">
            <dt className="font-bold">{words.numberLabel}</dt>
            <dd>{doc.number}</dd>
            <dt className="font-bold">{a.date}</dt>
            <dd>{formatDateLong(doc.at, timeZone)}</dd>
            <dt className="font-bold">{a.time}</dt>
            <dd>{time}</dd>
          </dl>
          {doc.by && <div className="mt-1 text-recu-gris">{words.by(doc.by)}</div>}
          {doc.cancelled && (
            <div className="mt-2 text-lg font-extrabold tracking-[0.08em]">{words.cancelled}</div>
          )}
        </div>
      </div>

      {/* Sur un téléphone, le tableau défile dans son cadre ; imprimé, il tient sur l'A4. */}
      <div
        role="region"
        aria-label={words.linesRegion}
        tabIndex={0}
        className="mt-6 overflow-x-auto outline-none focus-visible:ring-3 focus-visible:ring-ring/50 print:overflow-visible"
      >
        <table className="w-full min-w-[600px] border-collapse print:min-w-0">
          <thead className="table-header-group">
            <tr className="border-y-2 border-facture-filet bg-facture-accent-clair text-recu-encre">
              <th scope="col" className={cn(head, "text-left")}>
                {words.firstColumn}
              </th>
              <th scope="col" className={cn(head, "text-left")}>
                {a.columns.date}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {a.columns.principal}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {a.columns.paidBefore}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {a.columns.paidNow}
              </th>
              <th scope="col" className={cn(head, "text-right")}>
                {a.columns.rest}
              </th>
            </tr>
          </thead>
          <tbody>
            {doc.lines.map((line) => (
              <tr
                key={line.key}
                className="break-inside-avoid border-b border-recu-filet even:bg-recu-entete"
                data-testid="settlement-line"
              >
                <Cell>
                  <div className="font-bold">{line.title}</div>
                  {line.detail && <div className="text-[13px] text-recu-gris">{line.detail}</div>}
                </Cell>
                <Cell className="whitespace-nowrap">
                  {line.day ? formatDate(line.day, timeZone) : "—"}
                </Cell>
                <Cell className={amount}>{formatAmount(line.principal, currency)}</Cell>
                <Cell className={amount}>{formatAmount(line.paidBefore, currency)}</Cell>
                <Cell className={cn(amount, "font-bold")}>
                  {formatAmount(line.paidNow, currency)}
                </Cell>
                <Cell className={amount}>{formatAmount(line.balanceAfter, currency)}</Cell>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-4 flex break-inside-avoid flex-wrap items-start justify-between gap-6">
        <div className="min-w-0 flex-[1_1_240px]">
          <h2 id="reglement-moyens" className={label}>
            {r.paymentMethods}
          </h2>
          <ul aria-labelledby="reglement-moyens">
            {doc.parts.map((part) => (
              <li
                key={part.method}
                className="flex justify-between gap-4 border-b border-recu-filet py-1.5"
              >
                <span>{partName(part)}</span>
                <span className="numeric">{formatAmount(part.amount, currency)}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className="w-full max-w-[340px]">
          <div className="flex justify-between gap-4 border-y-2 border-facture-filet bg-facture-accent-clair px-3 py-2.5 text-lg font-extrabold text-recu-encre">
            <span>{words.amountLabel}</span>
            <span className="numeric">{formatAmount(doc.amount, currency)}</span>
          </div>
          <div className={cn(row, "font-bold")}>
            <span>{words.balanceLabel}</span>
            <span className="numeric">{formatAmount(doc.balanceAfter, currency)}</span>
          </div>
        </div>
      </div>

      <footer className="mt-10 flex break-inside-avoid flex-wrap items-end justify-between gap-6">
        <div className="min-w-0 flex-[1_1_280px]">
          <div className="text-lg font-extrabold">{words.closing}</div>
          {company.receipt_footer && (
            <div className="mt-3 whitespace-pre-line text-recu-gris">{company.receipt_footer}</div>
          )}
          <A4MadeWith text={words.madeWith} />
        </div>
        <div className="flex h-28 min-w-[220px] items-start justify-center rounded-[10px] border-2 border-recu-filet pt-2 text-recu-gris">
          <span>{r.signature}</span>
        </div>
      </footer>
      {doc.cancelled && <CancelledStamp text={words.cancelled} big />}
    </article>
  );
}
