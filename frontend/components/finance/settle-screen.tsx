"use client";

import {
  keepPreviousData,
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { Check, CheckCircle2, Loader2, Receipt, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { BackLink, keepFrom } from "@/components/back-link";
import { DraftBanner } from "@/components/draft-banner";
import { ErrorState } from "@/components/error-state";
import { FieldError } from "@/components/field-error";
import { PaymentAmount } from "@/components/kit/payment-amount";
import { PaymentMethodChips } from "@/components/kit/payment-method-chips";
import { PaymentSplit } from "@/components/kit/payment-split";
import { fieldClasses, RUBRIQUE_CLASSES } from "@/components/kit/rubrique";
import { SecondaryLink } from "@/components/kit/secondary-action";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { useDraft } from "@/hooks/use-draft";
import { useIsPhone } from "@/hooks/use-is-phone";
import { useCompanyLocale, useMe } from "@/hooks/use-me";
import { settlementPlan } from "@/lib/allocation";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { MONEY_KEYS, queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { draftOneOf, draftString } from "@/lib/drafts";

import { PdfActions } from "@/app/(app)/sales/pdf-actions";

import { InvoicePicker, type InvoiceRow } from "./invoice-picker";
import { formatAmount, formatDayMonth } from "@/lib/format";
import { labels } from "@/lib/labels";
import { daysUntil, DUE_SOON_DAYS } from "@/lib/money";
import {
  type Check as AmountCheck,
  debtPaymentCheck,
  debtShortcuts,
  typedAmount,
  wholeUnits,
} from "@/lib/payment-amount";
import { todayIn } from "@/lib/period";
import { initials, shortNames, sinceText } from "@/lib/people";
import { PAYMENT_METHODS } from "@/lib/payment-methods";
import { pdfFromResponse } from "@/lib/pdf-share";
import { checkSplit, splitParts, type SplitLine } from "@/lib/payment-split";
import { displayNumber } from "@/lib/units";
import { cn } from "@/lib/utils";

type Kind = "customer" | "supplier";
type Person = Schemas["PersonRow"];
type Method = Schemas["PaymentMethod"];
type OpenInvoice = Schemas["OpenInvoiceRow"];
type OpenDelivery = Schemas["OpenDeliveryRow"];

const t = labels.moneyScreens;
const SETUP = {
  customer: {
    copy: t.collect,
    rubrique: "clients",
    payer: "client",
    path: "/finance/collect",
    param: "customer",
    list: "/api/v1/analytics/customers",
  },
  supplier: {
    copy: t.pay,
    rubrique: "argent",
    payer: "fournisseur",
    path: "/finance/pay",
    param: "supplier",
    list: "/api/v1/analytics/suppliers",
  },
} as const;

/**
 * Le plus en retard d'abord (ADR 0140, ADR 0144), puis clients : la plus vieille dette ;
 * fournisseurs : l'échéance la plus proche.
 */
function byUrgency(kind: Kind) {
  return (a: Person, b: Person) => {
    if ((a.overdue_days ?? 0) !== (b.overdue_days ?? 0)) {
      return (b.overdue_days ?? 0) - (a.overdue_days ?? 0);
    }
    const left = kind === "customer" ? (a.owed_since ?? "") : (a.due_date ?? "9999");
    const right = kind === "customer" ? (b.owed_since ?? "") : (b.due_date ?? "9999");
    return left.localeCompare(right) || a.name.localeCompare(b.name, "fr");
  };
}

/** Raccourcis sous la recherche, tant qu'on n'a rien tapé (ADR 0151). */
const SHORTCUTS = 5;
/** Résultats d'une recherche : ceux qui doivent et répondent au nom ou au téléphone. */
const RESULTS = 20;

/**
 * Encaisser une dette (maquette 18 et 18b, violet) ou payer un fournisseur (19, bleu).
 *
 * Chercher d'abord (prompt 51, bloc C, ADR 0151) : une recherche en haut (nom ou téléphone,
 * sans accent, par le serveur, parmi ceux qui doivent) ; dessous, tant qu'on n'a rien
 * tapé, les 5 plus en retard. Rien n'est choisi d'avance, même avec un seul nom ; un lien
 * `?customer=` ou `?supplier=` choisit directement. Une fois la personne choisie : ses
 * factures (client) ou livraisons (fournisseur) cochées ligne par ligne (ADR 0140,
 * ADR 0144), le montant, les moyens, `POST /settlements` sous clé d'idempotence.
 */
export function SettleScreen({ kind }: { kind: Kind }) {
  const setup = SETUP[kind];
  const { currency } = useCompanyLocale();
  const router = useRouter();
  const searchParams = useSearchParams();
  const requested = searchParams.get(setup.param);
  const isPhone = useIsPhone();
  const [search, setSearch] = useState("");
  const term = useDebouncedValue(search.trim());
  // La personne choisie dans une recherche : gardée pendant que la liste change.
  const [chosen, setChosen] = useState<Record<string, Person>>({});
  // Celui qui vient de tout payer reste affiché, « Rien » en vert.
  const [cleared, setCleared] = useState<Record<string, Person>>({});

  const people = useQuery({
    queryKey: queryKeys.people.list(kind, { owing: true, page_size: 100 }),
    queryFn: () =>
      unwrap(
        api.GET(setup.list, {
          params: { query: { owing: true, page_size: 100 } },
        }),
      ),
  });
  const found = useQuery({
    queryKey: queryKeys.people.list(kind, { owing: true, search: term, page_size: RESULTS }),
    enabled: term.length > 0,
    placeholderData: keepPreviousData,
    queryFn: () =>
      unwrap(
        api.GET(setup.list, {
          params: { query: { owing: true, search: term, page_size: RESULTS } },
        }),
      ),
  });

  if (people.isError) {
    return <ErrorState error={people.error} onRetry={() => void people.refetch()} />;
  }
  const owing = [...(people.data?.items ?? [])].sort(byUrgency(kind));
  const selected = requested
    ? (owing.find((row) => row.id === requested) ??
      found.data?.items.find((row) => row.id === requested) ??
      chosen[requested] ??
      cleared[requested])
    : undefined;
  const isCleared =
    selected !== undefined &&
    !!cleared[selected.id] &&
    !owing.some((row) => row.id === selected.id);
  const total = people.data?.owed_total ?? "0";
  const tone = RUBRIQUE_CLASSES[setup.rubrique];

  const from = searchParams.get("from");
  const go = (id: string | null) =>
    router.replace(
      id
        ? `${setup.path}?${new URLSearchParams(keepFrom({ [setup.param]: id }, from)).toString()}`
        : `${setup.path}${from ? `?${new URLSearchParams(keepFrom({}, from)).toString()}` : ""}`,
      { scroll: false },
    );
  const pick = (person: Person) => {
    setChosen((all) => ({ ...all, [person.id]: person }));
    go(person.id);
  };

  const shown = term ? (found.data?.items ?? []) : owing.slice(0, SHORTCUTS);
  const searching = term.length > 0 && (found.isPending || found.isPlaceholderData);

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/finance", label: labels.moneyScreens.title }} />
      <div>
        <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{setup.copy.title}</h1>
        <p className="text-lg text-muted-foreground">
          {kind === "customer" ? (
            <>
              {t.collect.summary}{" "}
              <strong className={cn("font-extrabold numeric", tone.ink)}>
                {formatAmount(total, currency)}
              </strong>
            </>
          ) : (
            <>
              {t.pay.summary.before}{" "}
              <strong className={cn("font-extrabold numeric", tone.ink)}>
                {formatAmount(total, currency)}
              </strong>{" "}
              {t.pay.summary.after}
            </>
          )}
        </p>
      </div>

      {!people.data && !selected ? (
        <Skeleton className="h-[360px] w-full rounded-carte" />
      ) : selected ? (
        <div className="flex flex-wrap items-start gap-5">
          <div className="flex min-w-0 flex-[2_1_320px] flex-col gap-3 rounded-carte border border-border bg-card p-3">
            <PersonButton kind={kind} person={selected} picked cleared={isCleared} />
            <button
              type="button"
              onClick={() => go(null)}
              className="inline-flex min-h-cible items-center gap-2 self-start rounded-full border-2 border-input bg-card px-[18px] text-corps font-bold outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
            >
              <Search className="size-4" aria-hidden />
              {setup.copy.change}
            </button>
          </div>
          <SettlePanel
            key={selected.id}
            kind={kind}
            person={selected}
            onCleared={(person) => setCleared((all) => ({ ...all, [person.id]: person }))}
          />
        </div>
      ) : owing.length === 0 ? (
        <p role="status" className="rounded-carte border border-border bg-card p-carte text-lg">
          {setup.copy.nobody}
        </p>
      ) : (
        <section className="flex max-w-[640px] flex-col gap-3 rounded-carte border border-border bg-card p-3">
          <div className="relative">
            <Search
              className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-muted-foreground"
              aria-hidden
            />
            <input
              type="search"
              aria-label={setup.copy.search}
              placeholder={setup.copy.searchPlaceholder}
              autoComplete="off"
              // Le curseur est déjà dedans sur ordinateur ; sur téléphone, le clavier
              // n'apparaît qu'à l'appui.
              autoFocus={!isPhone}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              className={cn(
                fieldClasses(setup.rubrique),
                "min-h-[52px] w-full pr-4 pl-12 text-corps",
              )}
            />
          </div>
          {term && !searching && shown.length === 0 ? (
            <p role="status" className="px-2.5 py-4 text-libelle">
              {setup.copy.noMatch}
            </p>
          ) : (
            <>
              <h2 id={`${kind}-people`} className="px-2.5 pt-1 text-libelle">
                {term ? setup.copy.results : setup.copy.shortcuts}
              </h2>
              <ul
                aria-labelledby={`${kind}-people`}
                aria-busy={searching || undefined}
                className="flex flex-col gap-1"
              >
                {shown.map((person) => (
                  <li key={person.id}>
                    <PersonButton kind={kind} person={person} onPick={() => pick(person)} />
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}

      <SecondaryLink href="/finance/debts">{t.allDebts}</SecondaryLink>
    </div>
  );
}

/** Une personne qui doit : initiales, nom, retard ou échéance, montant. */
function PersonButton({
  kind,
  person,
  picked = false,
  cleared = false,
  onPick,
}: {
  kind: Kind;
  person: Person;
  picked?: boolean;
  /** Vient de tout payer : « Rien » en vert. */
  cleared?: boolean;
  onPick?: () => void;
}) {
  const setup = SETUP[kind];
  const { currency, timeZone } = useCompanyLocale();
  const today = todayIn(timeZone);
  const tone = RUBRIQUE_CLASSES[setup.rubrique];
  const soon =
    kind === "supplier" &&
    person.due_date !== null &&
    daysUntil(person.due_date, today) <= DUE_SOON_DAYS;
  const detail = cleared
    ? setup.copy.cleared
    : kind === "customer"
      ? person.overdue_days
        ? t.collect.lateDays(person.overdue_days)
        : person.owed_since
          ? sinceText(person.owed_since, timeZone)
          : null
      : person.overdue_days
        ? t.pay.lateDays(person.overdue_days)
        : person.due_date
          ? soon
            ? t.payBeforeSoon(formatDayMonth(person.due_date), daysUntil(person.due_date, today))
            : t.payBefore(formatDayMonth(person.due_date))
          : t.pay.noDue;
  const body = (
    <>
      <span
        aria-hidden
        className={cn(
          "flex size-[46px] shrink-0 items-center justify-center font-bold",
          kind === "customer" ? "rounded-full" : "rounded-[14px]",
          tone.solid,
        )}
      >
        {initials(person.name)}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[17px] font-bold text-foreground">{person.name}</span>
        <span
          className={cn(
            "block",
            person.overdue_days && !cleared
              ? "font-semibold text-depenses-encre"
              : soon && !cleared
                ? "font-semibold text-stock-encre"
                : "text-muted-foreground",
            kind === "supplier" && "font-semibold",
          )}
        >
          {detail}
        </span>
      </span>
      <span className={cn("text-lg font-extrabold numeric", cleared ? "text-marque" : tone.ink)}>
        {cleared ? setup.copy.nothing : formatAmount(person.owed, currency)}
      </span>
    </>
  );
  const classes = cn(
    "flex w-full items-center gap-3.5 rounded-[18px] border-2 px-3.5 text-left",
    kind === "customer" ? "min-h-[72px]" : "min-h-[76px]",
    picked ? tone.picked : "border-transparent",
  );
  if (!onPick) return <div className={classes}>{body}</div>;
  return (
    <button
      type="button"
      onClick={onPick}
      className={cn(
        classes,
        "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
      )}
    >
      {body}
    </button>
  );
}

function SettlePanel({
  kind,
  person,
  onCleared,
}: {
  kind: Kind;
  person: Person;
  onCleared: (person: Person) => void;
}) {
  const setup = SETUP[kind];
  const tone = RUBRIQUE_CLASSES[setup.rubrique];
  const queryClient = useQueryClient();
  const { currency, timeZone } = useCompanyLocale();
  const idempotency = useIdempotencyKey();
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<Method>("cash");
  const [done, setDone] = useState<string | null>(null);
  // Reçu (client, ADR 0142) ou pièce de paiement (fournisseur, ADR 0144) qui vient d'être
  // fait.
  const [receipt, setReceipt] = useState<{ id: string; no: string } | null>(null);
  const { data: me } = useMe();
  const [formError, setFormError] = useState<string | null>(null);
  // Factures (ADR 0140) ou livraisons (ADR 0144) cochées (`null` = toutes, l'ordre
  // affiché) et, en mode « Ajuster », le montant tapé pour chacune ; lignes soldées par ce
  // versement.
  const [checked, setChecked] = useState<string[] | null>(null);
  const [adjusted, setAdjusted] = useState<Record<string, string> | null>(null);
  const [settled, setSettled] = useState<InvoiceRow[]>([]);
  // Paiement mixte (ADR 0141) : `null` = un seul moyen, sinon une ligne par moyen.
  const [split, setSplit] = useState<SplitLine[] | null>(null);
  // Brouillon d'un encaissement ou d'un paiement (ADR 0101), un par personne ; la clé
  // d'idempotence voyage avec lui : un versement interrompu puis repris n'est jamais doublé.
  const saveKey = ["settle", kind, person.id];
  const saving = useIsMutating({ mutationKey: saveKey }) > 0;
  const draft = useDraft(
    {
      formId: `settle-${kind}`,
      version: 2,
      fields: ["amount", "method", "checked", "adjusted", "split", "idem"],
      meaningful: ["amount", "adjusted", "split"],
      keys: ["idem"],
      objectId: person.id,
      busy: saving,
    },
    {
      amount,
      method,
      checked: checked ?? undefined,
      adjusted: adjusted ?? undefined,
      split: split ?? undefined,
      idem: idempotency.key,
    },
    (fields) => {
      setAmount(draftString(fields.amount) ?? "");
      setMethod(draftOneOf(fields.method, PAYMENT_METHODS) ?? "cash");
      setChecked(draftIds(fields.checked));
      setAdjusted(draftAmounts(fields.adjusted));
      setSplit(draftSplit(fields.split));
      idempotency.restore(fields.idem);
    },
  );

  const invoices = useQuery({
    queryKey: queryKeys.people.history("customer", person.id, "open-invoices"),
    enabled: kind === "customer",
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/analytics/customers/{customer_id}/open-invoices", {
          params: { path: { customer_id: person.id } },
        }),
      ),
  });
  const deliveries = useQuery({
    queryKey: queryKeys.people.history("supplier", person.id, "open-deliveries"),
    enabled: kind === "supplier",
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/analytics/suppliers/{supplier_id}/open-deliveries", {
          params: { path: { supplier_id: person.id } },
        }),
      ),
  });
  const purchases = useQuery({
    queryKey: queryKeys.people.history("customer", person.id, "sales-100"),
    enabled: kind === "customer",
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/analytics/customers/{customer_id}/sales", {
          params: { path: { customer_id: person.id }, query: { page_size: 100 } },
        }),
      ),
  });

  const names = new Map(
    (purchases.data?.items ?? []).map((sale) => [sale.sale_id, shortNames(sale.item_names)]),
  );
  const copy = kind === "customer" ? t.collect.invoices : t.pay.deliveries;
  const lines: InvoiceRow[] =
    kind === "customer"
      ? (invoices.data?.items ?? []).map((row) => toRow(row, names))
      : (deliveries.data?.items ?? []).map(deliveryRow);
  const open = lines.map((row) => ({ id: row.id, balance: row.balance }));
  const due = open.reduce((sum, row) => sum + wholeUnits(row.balance), 0n);
  const loaded = kind === "customer" ? !!invoices.data : !!deliveries.data;
  const checkedIds = checked ?? open.map((row) => row.id);
  const plan = settlementPlan({ invoices: open, checked: checkedIds, amount, adjusted });
  const check = planCheck(plan, amount, due, lines, currency, copy, setup.payer);
  const shortcuts = debtShortcuts(plan.checkedTotal, currency).slice(0, 3);
  const invoiceRows: InvoiceRow[] = [
    ...lines,
    ...settled
      .filter((row) => !lines.some((line) => line.id === row.id))
      .map((row) => ({ ...row, settled: true })),
  ];

  const splitCheck = split ? checkSplit(split, typedAmount(amount), { exact: true }) : null;
  const splitError =
    splitCheck?.error && typedAmount(amount) > 0n
      ? splitMessage(splitCheck.error, splitCheck.total, typedAmount(amount), currency)
      : null;
  const ready = check.ok && !splitError;

  const toggle = (id: string) => {
    const next = checkedIds.includes(id)
      ? checkedIds.filter((other) => other !== id)
      : open.map((row) => row.id).filter((other) => other === id || checkedIds.includes(other));
    setChecked(next);
    const total = open
      .filter((row) => next.includes(row.id))
      .reduce((sum, row) => sum + wholeUnits(row.balance), 0n);
    setAmount(total > 0n ? total.toString() : "");
    if (adjusted) {
      setAdjusted(
        Object.fromEntries(Object.entries(adjusted).filter(([key]) => next.includes(key))),
      );
    }
    setFormError(null);
  };

  const settle = useMutation({
    mutationKey: saveKey,
    meta: { toastError: false },
    mutationFn: (body: Schemas["SettlementCreate"]) =>
      unwrap(api.POST("/api/v1/settlements", { body, headers: idempotency.headers })),
    onSuccess: (settlement, body) => {
      draft.clear();
      idempotency.renew();
      setReceipt(settlement.receipt_no ? { id: settlement.id, no: settlement.receipt_no } : null);
      const paidIds = new Map((body.allocations ?? []).map((a) => [a.debt_id, String(a.amount)]));
      setSettled((rows) => [
        ...rows,
        ...lines.filter((row) => wholeUnits(paidIds.get(row.id)) === wholeUnits(row.balance)),
      ]);
      setChecked(null);
      setAdjusted(null);
      const paid = body.parts.reduce((sum, part) => sum + wholeUnits(String(part.amount)), 0n);
      setSplit(null);
      const rest = due - paid;
      setDone(
        rest === 0n
          ? setup.copy.doneAll(person.name)
          : setup.copy.donePart(
              formatAmount(paid.toString(), currency),
              formatAmount(rest.toString(), currency),
            ),
      );
      if (rest === 0n) onCleared(person);
      setAmount("");
      for (const key of MONEY_KEYS) void queryClient.invalidateQueries({ queryKey: key });
    },
    onError: (error) => setFormError(errorMessage(error)),
  });

  const submit = () => {
    if (!ready || settle.isPending) return;
    // Les factures ou livraisons cochées, dans l'ordre affiché (ADR 0140, ADR 0144). Le
    // serveur refait chaque contrôle.
    const allocations = open
      .filter((row) => plan.shares[row.id] !== undefined)
      .map((row) => ({ debt_id: row.id, amount: (plan.shares[row.id] ?? 0n).toString() }));
    setFormError(null);
    setDone(null);
    settle.mutate({
      direction: kind === "customer" ? "inflow" : "outflow",
      parts: split ? splitParts(split) : [{ method, amount }],
      allocations,
    });
  };

  const owes = due > 0n;
  return (
    <section
      aria-label={person.name}
      className="flex min-w-0 flex-[3_1_460px] flex-col gap-5 rounded-carte border border-border bg-card p-carte"
    >
      {draft.restored && (
        <DraftBanner
          onClear={() => {
            setAmount("");
            setMethod("cash");
            setSplit(null);
            setChecked(null);
            setAdjusted(null);
            draft.clear();
          }}
        />
      )}
      {done && (
        <div
          role="status"
          className="flex items-center gap-3.5 rounded-champ bg-ventes-teinte px-4 py-3.5 text-lg font-bold text-marque"
        >
          {kind === "customer" && (
            <span
              aria-hidden
              className="flex size-11 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground"
            >
              <CheckCircle2 className="size-6" />
            </span>
          )}
          {done}
        </div>
      )}
      {done && receipt && (
        <div className="flex flex-wrap gap-3">
          <Link
            href={
              kind === "customer"
                ? `/finance/receipts/${receipt.id}`
                : `/finance/payments/${receipt.id}`
            }
            className={RECEIPT_BUTTON}
          >
            <Receipt className="size-[22px]" aria-hidden />
            {kind === "customer"
              ? labels.receipt.settlement.view
              : labels.receipt.supplierPayment.view}
          </Link>
          <PdfActions
            load={async () => {
              const query = { format: me?.company.receipt_format ?? "ticket" };
              const path = { settlement_id: receipt.id };
              return kind === "customer"
                ? pdfFromResponse(
                    await api.GET("/api/v1/settlements/{settlement_id}/receipt/pdf", {
                      params: { path, query },
                      parseAs: "blob",
                    }),
                    `Recu-${receipt.no}.pdf`,
                  )
                : pdfFromResponse(
                    await api.GET("/api/v1/settlements/{settlement_id}/payment-slip/pdf", {
                      params: { path, query },
                      parseAs: "blob",
                    }),
                    `Paiement-${receipt.no}.pdf`,
                  );
            }}
            title={
              kind === "customer"
                ? labels.receipt.settlement.title(displayNumber(receipt.no))
                : labels.receipt.supplierPayment.title(displayNumber(receipt.no))
            }
            className={RECEIPT_BUTTON}
          />
        </div>
      )}

      <div className="flex flex-wrap items-center gap-4">
        {kind === "customer" && (
          <span
            aria-hidden
            className={cn(
              "flex size-14 shrink-0 items-center justify-center rounded-full text-xl font-extrabold",
              tone.solid,
            )}
          >
            {initials(person.name)}
          </span>
        )}
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-2xl font-bold">{person.name}</h2>
          {kind === "customer" && person.phone && (
            <p className="numeric text-muted-foreground">{person.phone}</p>
          )}
        </div>
        <div className="text-right">
          <p className="font-semibold text-muted-foreground">
            {kind === "customer" ? t.collect.owesStill : t.pay.owe}
          </p>
          <p className={cn("text-[34px] leading-tight font-extrabold numeric", tone.ink)}>
            {loaded ? formatAmount(due.toString(), currency) : "…"}
          </p>
        </div>
      </div>

      {invoiceRows.length > 0 && (
        <div>
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-filet pb-2">
            <h3 className="text-[17px] font-bold">{copy.title}</h3>
            {open.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  setAdjusted(adjusted ? null : initialAdjustment(plan.shares));
                  setFormError(null);
                }}
                className="min-h-11 font-semibold text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                {adjusted ? copy.stopAdjust : copy.adjust}
              </button>
            )}
          </div>
          {open.length > 1 && <p className="pt-2 text-sm text-muted-foreground">{copy.hint}</p>}
          <InvoicePicker
            rows={invoiceRows}
            checked={checkedIds}
            onToggle={toggle}
            shares={amount ? plan.shares : {}}
            adjusted={adjusted}
            onAdjust={(id, value) => {
              setAdjusted((all) => ({ ...(all ?? {}), [id]: value }));
              setFormError(null);
            }}
            badLine={plan.badLine}
            currency={currency}
            timeZone={timeZone}
            copy={copy}
          />
        </div>
      )}

      {!loaded ? (
        <Skeleton className="h-96 w-full" />
      ) : owes ? (
        <form
          noValidate
          className="flex flex-col gap-5"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <PaymentAmount
            label={labels.payment[setup.payer].amount}
            value={amount}
            onChange={(value) => {
              setAmount(value);
              setFormError(null);
            }}
            shortcuts={shortcuts}
            check={check}
            rubrique={setup.rubrique}
            placeholder={labels.payment.typeAmount}
            shortcutsClassName="sm:grid-cols-3"
            padClassName="max-w-[420px]"
          />
          {split && splitCheck ? (
            <PaymentSplit
              lines={split}
              onChange={(lines) => {
                setSplit(lines);
                setFormError(null);
              }}
              check={splitCheck}
              restText={labels.payment.split.restToCover}
              errorText={splitError}
              currency={currency}
              rubrique={setup.rubrique}
            />
          ) : (
            <PaymentMethodChips
              value={method}
              onChange={setMethod}
              rubrique={setup.rubrique}
              tone="teinte"
              stretch
            />
          )}
          <button
            type="button"
            onClick={() => {
              setSplit(split ? null : [{ method, amount: typedAmount(amount) > 0n ? amount : "" }]);
              setFormError(null);
            }}
            className="min-h-11 self-start font-semibold text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            {split ? labels.payment.split.close : labels.payment.split.open}
          </button>
          <FieldError message={formError} />
          <button
            type="submit"
            disabled={!ready || settle.isPending}
            className={cn(
              "flex min-h-[68px] items-center justify-center gap-2.5 rounded-bouton text-[21px] font-bold",
              "outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-45",
              tone.solid,
            )}
          >
            {settle.isPending ? (
              <Loader2 className="size-6 animate-spin" aria-hidden />
            ) : (
              kind === "customer" && <Check className="size-6" aria-hidden />
            )}
            {setup.copy.submit(formatAmount(ready ? amount : "0", currency))}
          </button>
        </form>
      ) : null}
    </section>
  );
}

/** Une facture du serveur en ligne de l'écran. */
function toRow(row: OpenInvoice, names: Map<string, string>): InvoiceRow {
  const t = labels.moneyScreens.collect.invoices;
  return {
    id: row.debt_id,
    title: row.sale_no ? t.number(displayNumber(row.sale_no)) : t.manual,
    names: row.sale_id ? (names.get(row.sale_id) ?? null) : null,
    invoiceDate: row.invoice_date,
    principal: row.principal,
    amountPaid: row.amount_paid,
    balance: row.balance,
    dueDate: row.due_date,
    overdueDays: row.overdue_days,
  };
}

/** Une livraison du serveur en ligne de l'écran (ADR 0144). */
function deliveryRow(row: OpenDelivery): InvoiceRow {
  const t = labels.moneyScreens.pay.deliveries;
  const more = row.line_count - row.product_names.length;
  const items = shortNames(row.product_names) + (more > 0 ? ` +${more}` : "");
  return {
    id: row.debt_id,
    title: row.product_names.length ? t.number(items) : t.manual,
    names: null,
    invoiceDate: row.delivered_at,
    principal: row.principal,
    amountPaid: row.amount_paid,
    balance: row.balance,
    dueDate: row.due_date,
    overdueDays: row.overdue_days,
  };
}

/** « Ajuster » part de la répartition du moment : chaque ligne garde ce qu'elle recevait. */
function initialAdjustment(shares: Record<string, bigint>): Record<string, string> {
  return Object.fromEntries(Object.entries(shares).map(([id, share]) => [id, share.toString()]));
}

/** Message sous le montant, d'après le plan de règlement (ADR 0140). */
function planCheck(
  plan: ReturnType<typeof settlementPlan>,
  amount: string,
  due: bigint,
  rows: readonly InvoiceRow[],
  currency: string,
  t: typeof labels.moneyScreens.collect.invoices | typeof labels.moneyScreens.pay.deliveries,
  payer: "client" | "fournisseur",
): AmountCheck {
  const money = (value: bigint) => formatAmount(value.toString(), currency);
  const allChecked = plan.checkedTotal === due;
  switch (plan.error) {
    case null:
      return debtPaymentCheck(amount, due, payer, currency);
    case "none_checked":
      return { ok: false, tone: "attente", message: t.noneChecked };
    case "empty":
      return debtPaymentCheck("", due, payer, currency);
    case "too_much":
      return allChecked
        ? debtPaymentCheck(amount, due, payer, currency)
        : { ok: false, tone: "trop", message: t.tooMuch(money(plan.checkedTotal)) };
    case "line_too_much": {
      const row = rows.find((one) => one.id === plan.badLine);
      return {
        ok: false,
        tone: "trop",
        message: t.lineTooMuch(row?.title ?? "", money(wholeUnits(row?.balance))),
      };
    }
    case "sum_mismatch":
      return {
        ok: false,
        tone: "trop",
        message: t.sumMismatch(money(plan.adjustedTotal), money(typedAmount(amount))),
      };
  }
}

function draftIds(value: unknown): string[] | null {
  return Array.isArray(value) && value.every((id) => typeof id === "string")
    ? (value as string[])
    : null;
}

function draftAmounts(value: unknown): Record<string, string> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const entries = Object.entries(value as Record<string, unknown>).filter(
    (entry): entry is [string, string] => typeof entry[1] === "string" && /^\d*$/.test(entry[1]),
  );
  return Object.fromEntries(entries);
}

const RECEIPT_BUTTON = cn(
  "inline-flex min-h-bouton items-center justify-center gap-2.5 rounded-bouton border-2 border-input bg-card px-5 text-[17px] font-bold text-foreground",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
);

/** Le refus d'un paiement mixte, en mots (ADR 0141). */
function splitMessage(
  error: NonNullable<ReturnType<typeof checkSplit>["error"]>,
  total: bigint,
  amount: bigint,
  currency: string,
): string {
  const t = labels.payment.split.errors;
  const money = (value: bigint) => formatAmount(value.toString(), currency);
  switch (error) {
    case "empty_line":
      return t.empty_line;
    case "duplicate":
      return t.duplicate;
    case "too_much":
    case "not_equal":
      return t.not_equal(money(total), money(amount));
  }
}

function draftSplit(value: unknown): SplitLine[] | null {
  if (!Array.isArray(value) || value.length === 0) return null;
  const lines = value.filter(
    (line): line is SplitLine =>
      !!line &&
      typeof line === "object" &&
      PAYMENT_METHODS.includes((line as SplitLine).method) &&
      typeof (line as SplitLine).amount === "string" &&
      /^\d*$/.test((line as SplitLine).amount),
  );
  return lines.length ? lines.slice(0, 4) : null;
}
