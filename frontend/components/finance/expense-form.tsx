"use client";

import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Loader2 } from "lucide-react";
import { useId, useMemo, useState } from "react";

import { DraftBanner } from "@/components/draft-banner";
import { FieldError } from "@/components/field-error";
import { AmountField, NumericPad } from "@/components/kit/amount-field";
import { ChoiceGroup } from "@/components/kit/choice-group";
import { ChoiceTiles } from "@/components/kit/choice-tile";
import { Dropdown, DropdownAction } from "@/components/kit/dropdown";
import { PaymentMethodChips } from "@/components/kit/payment-method-chips";
import { fieldClasses } from "@/components/kit/rubrique";
import { TODAY, WhenChips, whenDay, type When } from "@/components/kit/when-chips";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDraft } from "@/hooks/use-draft";
import { useCompanyLocale } from "@/hooks/use-me";
import { usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { MONEY_KEYS, queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import { draftOneOf, draftString, draftWhen } from "@/lib/drafts";
import { missingReason, splitTypes } from "@/lib/expense-form";
import { expenseIcon } from "@/lib/expense-icons";
import { formatAmount } from "@/lib/format";
import { zonedDateTimeIso } from "@/lib/format/zoned";
import { labels } from "@/lib/labels";
import { PAYMENT_METHODS } from "@/lib/payment-methods";
import { typedAmount } from "@/lib/payment-amount";
import { todayIn } from "@/lib/period";
import { cn } from "@/lib/utils";

type Category = Schemas["ExpenseCategoryRead"];
type Method = Schemas["PaymentMethod"];
type Kind = Schemas["ExpenseKind"];

/** Brouillon de « Nouvelle dépense » (ADR 0101) : la note voyage avec lui (ADR 0151). */
const DRAFT = {
  formId: "expense",
  version: 2,
  fields: ["categoryId", "amount", "when", "method", "note", "idem"],
  meaningful: ["amount", "note"],
  keys: ["idem"],
} as const;
const SAVE_KEY = ["expense", "create"];
const NOTE_MAX = 120;
const t = labels.moneyScreens.expensesScreen;

/**
 * Nouvelle dépense (prompt 51, bloc D, ADR 0151), le même formulaire sur l'écran Dépenses
 * et dans la fenêtre « Nouvelle dépense » :
 *
 * 1. « Pour quoi ? » : tuiles à icône ; au-delà de 4 types, les 4 plus utilisés sur 90 jours
 *    et « Autre type ▾ » ; « + Nouveau type » le crée et le choisit sur place ;
 * 2. « Combien ? », avec le pavé ; 3. « Payé avec », espèces d'abord ; 4. « Quand ? » ;
 * 5. « Note (facultatif) », 120 caractères.
 *
 * Le bouton dit le montant et, grisé, la raison. Après l'envoi, le montant et la note se
 * vident ; le type, le moyen et la date restent pour enchaîner. Le décaissement part dans
 * la même transaction, sous la même clé d'idempotence (ADR 0053).
 */
export function ExpenseForm({
  withDraft = false,
  onSaved,
  picked,
}: {
  /** L'écran Dépenses garde un brouillon ; la fenêtre, non. */
  withDraft?: boolean;
  onSaved?: () => void;
  /** Type ajouté depuis « Gérer les types de dépenses » : il arrive déjà choisi. */
  picked?: Category | null;
}) {
  const queryClient = useQueryClient();
  const { currency, timeZone } = useCompanyLocale();
  const canPay = usePermission("payments:create");
  const canCreateType = usePermission("expenses:create");
  const idempotency = useIdempotencyKey();
  const noteId = useId();
  const [categoryId, setCategoryId] = useState<string | undefined>(undefined);
  const [amount, setAmount] = useState("");
  const [when, setWhen] = useState<When>(TODAY);
  const [method, setMethod] = useState<Method>("cash");
  const [note, setNote] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [created, setCreated] = useState<Category | null>(null);
  const today = todayIn(timeZone);
  const saving = useIsMutating({ mutationKey: SAVE_KEY }) > 0;
  const draft = useDraft(
    { ...DRAFT, enabled: withDraft, busy: saving },
    { categoryId, amount, when, method, note, idem: idempotency.key },
    (fields) => {
      setCategoryId(draftString(fields.categoryId));
      setAmount(draftString(fields.amount) ?? "");
      setWhen(draftWhen(fields.when) ?? TODAY);
      setMethod(draftOneOf(fields.method, PAYMENT_METHODS) ?? "cash");
      setNote((draftString(fields.note) ?? "").slice(0, NOTE_MAX));
      idempotency.restore(fields.idem);
    },
  );
  const resetForm = () => {
    setCategoryId(undefined);
    setAmount("");
    setWhen(TODAY);
    setMethod("cash");
    setNote("");
    draft.clear();
  };

  const categories = useQuery({
    queryKey: queryKeys.expenseCategories.all,
    queryFn: () =>
      unwrap(api.GET("/api/v1/expense-categories", { params: { query: { page_size: 100 } } })),
  });
  const all = useMemo(() => {
    const items = categories.data?.items ?? [];
    return created && !items.some((item) => item.id === created.id) ? [...items, created] : items;
  }, [categories.data, created]);
  const { tiles, others } = splitTypes(all);
  const category = all.find((item) => item.id === categoryId);

  const create = useMutation({
    mutationKey: SAVE_KEY,
    meta: { toastError: false },
    mutationFn: (body: Schemas["ExpenseCreate"]) =>
      unwrap(api.POST("/api/v1/expenses", { body, headers: idempotency.headers })),
    onSuccess: (_data, body) => {
      draft.clear();
      idempotency.renew();
      for (const key of MONEY_KEYS) void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: queryKeys.expenseCategories.all });
      setDone(t.saved(formatAmount(String(body.amount), currency), body.label));
      setAmount("");
      setNote("");
      onSaved?.();
    },
    onError: (error) => setFormError(errorMessage(error)),
  });

  const reason = missingReason(category?.id, amount);
  const ready = reason === null && !create.isPending;

  const choose = (id: string) => {
    setCategoryId(id);
    setDone(null);
  };
  // Un type ajouté depuis le panneau arrive déjà choisi (une fois par type reçu).
  const [seenPicked, setSeenPicked] = useState(picked);
  if (picked && picked !== seenPicked) {
    setSeenPicked(picked);
    setCreated(picked);
    setCategoryId(picked.id);
    setDone(null);
  }

  const submit = () => {
    if (!category || !ready) return;
    const day = whenDay(when, timeZone);
    setFormError(null);
    setDone(null);
    create.mutate({
      category_id: category.id,
      label: category.name,
      note: note.trim() || null,
      amount,
      spent_at: day,
      // Payée hier ou un autre jour : la sortie de caisse est datée de ce jour-là, à midi.
      payment: canPay
        ? { method, paid_at: day === today ? null : zonedDateTimeIso(`${day}T12:00`, timeZone) }
        : null,
    });
  };

  const [naming, setNaming] = useState(false);
  const amountText = formatAmount(String(typedAmount(amount)), currency);

  return (
    <form
      noValidate
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {draft.restored && <DraftBanner onClear={resetForm} />}
      {done && (
        <div
          role="status"
          className="flex items-center gap-3 rounded-champ bg-ventes-teinte px-4 py-3.5 font-bold text-marque"
        >
          <CheckCircle2 className="size-5 shrink-0" aria-hidden />
          {done}
        </div>
      )}

      <div className="space-y-1.5">
        <p className="text-libelle">{t.forWhat}</p>
        {!categories.data ? (
          <Skeleton className="h-28 w-full" />
        ) : (
          <>
            {tiles.length === 0 && !canCreateType && (
              <p className="text-muted-foreground">{t.noCategories}</p>
            )}
            {tiles.length > 0 && (
              <ChoiceTiles
                label={t.forWhat}
                value={tiles.some((item) => item.id === categoryId) ? categoryId : undefined}
                onValueChange={choose}
                rubrique="depenses"
                size="compacte"
                className="grid-cols-2 gap-2"
                choices={tiles.map((item) => ({
                  value: item.id,
                  label: item.name,
                  icon: expenseIcon(item.name, item.icon),
                }))}
              />
            )}
            <div className="flex flex-wrap items-center gap-2.5">
              {others.length > 0 && (
                <Dropdown
                  variant="filter"
                  rubrique="depenses"
                  label={t.otherType}
                  value={
                    others.some((item) => item.id === categoryId) ? (categoryId ?? null) : null
                  }
                  options={others.map((item) => ({ value: item.id, label: item.name }))}
                  onChange={(next) => next && choose(next)}
                  footer={
                    canCreateType
                      ? (close) => (
                          <DropdownAction
                            onClick={() => {
                              close();
                              setNaming(true);
                            }}
                          >
                            {t.newType}
                          </DropdownAction>
                        )
                      : undefined
                  }
                />
              )}
              {canCreateType && others.length === 0 && !naming && (
                <button
                  type="button"
                  onClick={() => setNaming(true)}
                  className="inline-flex min-h-cible items-center gap-2 rounded-full border-2 border-dashed border-input bg-card px-[18px] text-corps font-bold outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  {t.newType}
                </button>
              )}
            </div>
            {naming && (
              <NewTypeForm
                onCancel={() => setNaming(false)}
                onCreated={(type) => {
                  setCreated(type);
                  choose(type.id);
                  setNaming(false);
                }}
              />
            )}
          </>
        )}
      </div>

      <div className="space-y-2">
        <AmountField
          size="rendu"
          label={t.howMuch}
          value={amount}
          onChange={(value) => {
            setAmount(value);
            setDone(null);
          }}
          rubrique="depenses"
          placeholder={labels.payment.typeAmount}
        />
        <NumericPad
          value={amount}
          onChange={setAmount}
          rubrique="depenses"
          size="cible"
          // Sur téléphone, le champ ouvre le clavier numérique : pas de pavé en plus (ADR 0151).
          className="max-w-[360px] max-sm:hidden"
        />
      </div>

      {canPay && (
        <PaymentMethodChips
          value={method}
          onChange={setMethod}
          rubrique="depenses"
          tone="teinte"
          label={t.paidWith}
          stretch
        />
      )}
      <WhenChips value={when} onChange={setWhen} timeZone={timeZone} stretch />

      <div className="space-y-1.5">
        <div className="flex items-baseline justify-between gap-2">
          <label htmlFor={noteId} className="text-libelle">
            {t.note}
          </label>
          <span id={`${noteId}-count`} className="text-petit numeric text-muted-foreground">
            {t.noteCount(note.length)}
          </span>
        </div>
        <input
          id={noteId}
          value={note}
          maxLength={NOTE_MAX}
          autoComplete="off"
          placeholder={t.notePlaceholder}
          aria-describedby={`${noteId}-count`}
          onChange={(event) => setNote(event.target.value)}
          className={cn(fieldClasses("depenses"), "min-h-cible px-4 text-corps")}
        />
      </div>

      <FieldError message={formError} />
      <button
        type="submit"
        disabled={!ready}
        aria-describedby={reason ? `${noteId}-reason` : undefined}
        className={cn(
          "flex min-h-14 items-center justify-center gap-2.5 rounded-bouton bg-depenses text-lg font-bold text-primary-foreground",
          "outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-45",
        )}
      >
        {create.isPending && <Loader2 className="size-6 animate-spin" aria-hidden />}
        {typedAmount(amount) > 0n ? t.save(amountText) : t.submit}
      </button>
      {reason && (
        <p id={`${noteId}-reason`} className="-mt-2 text-center text-muted-foreground">
          {t.missing[reason]}
        </p>
      )}
    </form>
  );
}

/** « + Nouveau type » : le nom et sa nature, créé sans quitter le formulaire. */
function NewTypeForm({
  onCreated,
  onCancel,
}: {
  onCreated: (type: Category) => void;
  onCancel: () => void;
}) {
  const queryClient = useQueryClient();
  const id = useId();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Kind>("variable");
  const [error, setError] = useState<string | null>(null);
  const f = labels.finance.expenses;

  const create = useMutation({
    meta: { toastError: false },
    mutationFn: (body: Schemas["ExpenseCategoryCreate"]) =>
      unwrap(api.POST("/api/v1/expense-categories", { body })),
    onSuccess: (type) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.expenseCategories.all });
      onCreated(type);
    },
    onError: (caught) => setError(errorMessage(caught)),
  });

  const submit = () => {
    if (!name.trim()) {
      setError(labels.validation.required);
      return;
    }
    if (!create.isPending) create.mutate({ name: name.trim(), kind });
  };

  return (
    <div className="flex flex-col gap-3 rounded-champ border-2 border-dashed border-input p-3.5">
      <div className="space-y-1.5">
        <label htmlFor={id} className="block text-petit font-bold">
          {t.newTypeName}
        </label>
        <input
          id={id}
          autoFocus
          value={name}
          maxLength={120}
          autoComplete="off"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          onChange={(event) => {
            setName(event.target.value);
            setError(null);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              submit();
            }
          }}
          className={cn(fieldClasses("depenses"), "min-h-cible px-4 text-corps")}
        />
      </div>
      <div>
        <p className="mb-2 text-petit font-bold">{f.categoryKind}</p>
        <ChoiceGroup
          label={f.categoryKind}
          rubrique="depenses"
          value={kind}
          onValueChange={setKind}
          choices={[
            { value: "fixed", label: f.kind.fixed },
            { value: "variable", label: f.kind.variable },
          ]}
        />
      </div>
      {error && (
        <p id={`${id}-error`} role="alert" className="text-petit text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2.5">
        <Button
          type="button"
          variant="depenses"
          size="standard"
          disabled={create.isPending}
          onClick={submit}
        >
          {create.isPending && <Loader2 className="animate-spin" aria-hidden />}
          {t.addType}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>
          {labels.common.cancel}
        </Button>
      </div>
    </div>
  );
}
