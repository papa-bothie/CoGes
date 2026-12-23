"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Pencil, X } from "lucide-react";
import { createElement, useEffect, useId, useState } from "react";

import { FieldError } from "@/components/field-error";
import { fieldClasses } from "@/components/kit/rubrique";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Can, usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import {
  EXPENSE_ICON_KEYS,
  EXPENSE_ICONS,
  expenseIcon,
  guessExpenseIcon,
  sortExpenseTypes,
  type ExpenseIconKey,
} from "@/lib/expense-icons";
import { labels } from "@/lib/labels";
import { UNDO_DURATION_MS } from "@/lib/undo-toast";
import { cn } from "@/lib/utils";

type Category = Schemas["ExpenseCategoryRead"];
type Kind = Schemas["ExpenseKind"];

const t = labels.finance.expenses;

/**
 * « Gérer les types de dépenses » (prompt 51, bloc D ; refait le 23 décembre 2026, ADR 0151) :
 * panneau de 480 px au plus, plein écran sur téléphone, qui défile en entier. L'ajout est en
 * haut, sur une ligne ; puis une ligne de 56 px par type, par ordre alphabétique, « Autre »
 * en dernier. Un message dans le panneau (pas un toast, qui passerait dessous) dit ce qui vient
 * de se faire, avec « Annuler » après un retrait.
 */
export function ExpenseCategoriesDialog({
  open,
  onOpenChange,
  categories,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  categories: readonly Category[];
  /** Le type ajouté, pour le formulaire qui le prend déjà choisi. */
  onCreated?: (category: Category) => void;
}) {
  const queryClient = useQueryClient();
  const queryKey = queryKeys.expenseCategories.all;
  const [notice, setNotice] = useState<string | null>(null);
  const [removed, setRemoved] = useState<Category | null>(null);
  const [created, setCreated] = useState<Category | null>(null);
  const restore = useMutation({
    mutationFn: (category: Category) =>
      unwrap(
        api.POST("/api/v1/expense-categories/{category_id}/restore", {
          params: { path: { category_id: category.id } },
        }),
      ),
    onSuccess: () => {
      setRemoved(null);
      void queryClient.invalidateQueries({ queryKey });
    },
  });
  // Même texte et même durée que `showUndo` (ADR 0150).
  useEffect(() => {
    if (!removed) return;
    const timer = window.setTimeout(() => setRemoved(null), UNDO_DURATION_MS);
    return () => window.clearTimeout(timer);
  }, [removed]);

  // Le type ajouté paraît tout de suite, avant que la liste revienne du serveur.
  const all =
    created && !categories.some((item) => item.id === created.id)
      ? [...categories, created]
      : categories;
  const sorted = sortExpenseTypes(all);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className={cn(
          "max-h-dvh grid-cols-[minmax(0,1fr)] content-start gap-4 overflow-y-auto p-5 sm:max-h-[calc(100dvh-2rem)] sm:max-w-[480px]",
          "max-sm:inset-0 max-sm:h-dvh max-sm:max-w-none max-sm:translate-x-0 max-sm:translate-y-0 max-sm:rounded-none",
        )}
        showCloseButton={false}
      >
        <DialogHeader className="flex-row items-center justify-between gap-3">
          <DialogTitle className="text-titre-carte">{t.categoriesTitle}</DialogTitle>
          <DialogDescription className="sr-only">{t.categoriesHint}</DialogDescription>
          {/* Croix de 48 px, même à la souris (la croix générique n'en fait 48 qu'au toucher). */}
          <DialogClose asChild>
            <Button type="button" variant="ghost" className="-mr-2 size-12 shrink-0">
              <X className="size-5" aria-hidden />
              <span className="sr-only">{labels.common.closeDialog}</span>
            </Button>
          </DialogClose>
        </DialogHeader>
        <Can permission="expenses:create">
          <NewTypeRow
            onCreated={(category) => {
              setCreated(category);
              setRemoved(null);
              setNotice(t.categoryCreated);
              onCreated?.(category);
            }}
          />
        </Can>
        <div role="status" aria-live="polite">
          {removed ? (
            <div className="flex min-h-cible items-center justify-between gap-3 rounded-champ bg-voile px-4 py-1 font-bold">
              {t.typeRemoved(removed.name)}
              <Button
                type="button"
                variant="outline"
                className="min-h-cible"
                disabled={restore.isPending}
                onClick={() => restore.mutate(removed)}
              >
                {labels.kit.undo}
              </Button>
            </div>
          ) : (
            notice && <p className="text-petit font-bold text-muted-foreground">{notice}</p>
          )}
        </div>
        {sorted.length === 0 ? (
          <p className="text-corps text-muted-foreground">{t.noCategories}</p>
        ) : (
          <ul aria-label={t.categoriesTitle} className="-mt-2">
            {sorted.map((category) => (
              <CategoryRow
                key={category.id}
                category={category}
                onSaved={() => {
                  setRemoved(null);
                  setNotice(t.typeSaved);
                }}
                onRemoved={(gone) => {
                  setNotice(null);
                  setRemoved(gone);
                }}
              />
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** Fixe ou variable : deux choix et la phrase qui les explique. */
function KindPicker({ value, onChange }: { value: Kind; onChange: (kind: Kind) => void }) {
  const hintId = useId();
  return (
    <div className="space-y-1.5">
      <SegmentedControl
        aria-label={t.categoryKind}
        value={value}
        onValueChange={onChange}
        itemClassName="min-h-cible px-4 text-corps font-bold"
        options={[
          { value: "fixed", label: t.kind.fixed },
          { value: "variable", label: t.kind.variable },
        ]}
      />
      <p id={hintId} className="text-petit text-muted-foreground">
        {t.categoryKindHint}
      </p>
    </div>
  );
}

/** Grille des quinze icônes, 48 px chacune ; l'icône choisie est marquée. */
function IconGrid({
  value,
  onChange,
}: {
  value: ExpenseIconKey;
  onChange: (icon: ExpenseIconKey) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1.5 text-petit font-bold">{t.typeIcon}</legend>
      <div className="grid grid-cols-[repeat(auto-fill,48px)] gap-1.5">
        {EXPENSE_ICON_KEYS.map((key) => {
          const Choice = EXPENSE_ICONS[key];
          const picked = value === key;
          return (
            <button
              key={key}
              type="button"
              aria-pressed={picked}
              aria-label={t.iconNames[key]}
              title={t.iconNames[key]}
              onClick={() => onChange(key)}
              className={cn(
                "flex size-12 items-center justify-center rounded-mini border-2 outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                picked
                  ? "border-depenses bg-depenses-teinte text-depenses-encre"
                  : "border-input bg-card hover:bg-voile",
              )}
            >
              <Choice className="size-5" aria-hidden />
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}

/**
 * Ajouter un type : « Nouveau type » et « Ajouter » sur une ligne, Fixe ou variable dessous.
 * La grille d'icônes s'ouvre dès qu'un nom est tapé, avec l'icône que le nom suggère.
 */
function NewTypeRow({ onCreated }: { onCreated: (category: Category) => void }) {
  const queryClient = useQueryClient();
  const inputId = useId();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Kind>("fixed");
  const [icon, setIcon] = useState<ExpenseIconKey | null>(null);
  const [error, setError] = useState<string | null>(null);
  const shownIcon = icon ?? guessExpenseIcon(name);

  const create = useMutation({
    meta: { toastError: false },
    mutationFn: (body: Schemas["ExpenseCategoryCreate"]) =>
      unwrap(api.POST("/api/v1/expense-categories", { body })),
    onSuccess: (category) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.expenseCategories.all });
      setName("");
      setIcon(null);
      setError(null);
      onCreated(category);
    },
    onError: (caught) => setError(errorMessage(caught)),
  });

  return (
    <form
      noValidate
      className="flex flex-col gap-3 rounded-champ bg-voile p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (!name.trim()) {
          setError(labels.validation.required);
          return;
        }
        if (!create.isPending) create.mutate({ name: name.trim(), kind, icon: shownIcon });
      }}
    >
      <div className="flex gap-2">
        <label htmlFor={inputId} className="sr-only">
          {t.categoryName}
        </label>
        <input
          id={inputId}
          value={name}
          maxLength={120}
          autoComplete="off"
          placeholder={t.categoryName}
          aria-invalid={error ? true : undefined}
          onChange={(event) => {
            setName(event.target.value);
            setError(null);
          }}
          className={cn(fieldClasses("depenses"), "min-h-cible min-w-0 flex-1 px-4 text-corps")}
        />
        <Button
          type="submit"
          variant="depenses"
          className="min-h-cible rounded-champ px-5 text-corps font-bold"
          disabled={create.isPending}
        >
          {create.isPending && <Loader2 className="animate-spin" aria-hidden />}
          {t.addCategory}
        </Button>
      </div>
      <KindPicker value={kind} onChange={setKind} />
      {name.trim() !== "" && <IconGrid value={shownIcon} onChange={setIcon} />}
      <FieldError message={error} />
    </form>
  );
}

/**
 * Une ligne de 56 px : icône, nom, « Fixe » ou « Variable », crayon. Au crayon : renommer,
 * changer l'icône, passer de fixe à variable tant que le type n'a pas de dépense ; « Retirer »
 * (avec « Annuler ») sans dépense, « Cacher » ou « Remontrer » avec.
 */
function CategoryRow({
  category,
  onSaved,
  onRemoved,
}: {
  category: Category;
  onSaved: () => void;
  onRemoved: (category: Category) => void;
}) {
  const queryClient = useQueryClient();
  const canEdit = usePermission("expenses:update");
  const canRemove = usePermission("expenses:delete");
  const inputId = useId();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(category.name);
  const [icon, setIcon] = useState<ExpenseIconKey>(
    category.icon ?? guessExpenseIcon(category.name),
  );
  const [kind, setKind] = useState<Kind>(category.kind);
  const [error, setError] = useState<string | null>(null);
  const refresh = () =>
    void queryClient.invalidateQueries({ queryKey: queryKeys.expenseCategories.all });
  const path = { params: { path: { category_id: category.id } } };

  const update = useMutation({
    meta: { toastError: false },
    mutationFn: (body: Schemas["ExpenseCategoryUpdate"]) =>
      unwrap(api.PATCH("/api/v1/expense-categories/{category_id}", { ...path, body })),
    onSuccess: (_data, body) => {
      refresh();
      setError(null);
      if (body.hidden === undefined) {
        onSaved();
        setEditing(false);
      }
    },
    onError: (caught) => setError(errorMessage(caught)),
  });
  const remove = useMutation({
    meta: { toastError: false },
    mutationFn: () => unwrap(api.DELETE("/api/v1/expense-categories/{category_id}", path)),
    onSuccess: () => {
      refresh();
      onRemoved(category);
    },
    onError: (caught) => setError(errorMessage(caught)),
  });

  return (
    <li className="border-t border-filet first:border-t-0">
      <div className="flex min-h-14 items-center gap-3 py-1">
        <span
          aria-hidden
          className="flex size-8 shrink-0 items-center justify-center rounded-mini bg-depenses-teinte text-depenses-encre"
        >
          {createElement(expenseIcon(category.name, category.icon), { className: "size-4" })}
        </span>
        <span className="min-w-0 flex-1 truncate text-corps font-bold">{category.name}</span>
        {category.hidden && <Badge variant="neutral">{t.hiddenBadge}</Badge>}
        <Badge variant="neutral">{t.kind[category.kind]}</Badge>
        {canEdit && (
          <Button
            type="button"
            variant="ghost"
            className="size-12 shrink-0"
            aria-label={t.editType(category.name)}
            aria-expanded={editing}
            onClick={() => setEditing((value) => !value)}
          >
            <Pencil className="size-5" aria-hidden />
          </Button>
        )}
      </div>
      {editing && (
        <form
          noValidate
          className="mb-3 flex flex-col gap-3 rounded-champ bg-voile p-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (!name.trim()) {
              setError(labels.validation.required);
              return;
            }
            update.mutate({
              name: name.trim(),
              icon,
              ...(!category.has_expenses && kind !== category.kind ? { kind } : {}),
            });
          }}
        >
          <div>
            <label htmlFor={inputId} className="mb-1.5 block text-petit font-bold">
              {t.newName}
            </label>
            <input
              id={inputId}
              value={name}
              maxLength={120}
              autoComplete="off"
              onChange={(event) => setName(event.target.value)}
              className={cn(fieldClasses("depenses"), "min-h-cible px-4 text-corps")}
            />
          </div>
          <IconGrid value={icon} onChange={setIcon} />
          {category.has_expenses ? (
            <p className="text-petit text-muted-foreground">{t.kindFrozen}</p>
          ) : (
            <KindPicker value={kind} onChange={setKind} />
          )}
          {category.hidden && <p className="text-petit text-muted-foreground">{t.hiddenHint}</p>}
          <FieldError message={error} />
          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              variant="depenses"
              className="min-h-cible rounded-champ px-5 text-corps font-bold"
              disabled={update.isPending}
            >
              {update.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t.saveType}
            </Button>
            {category.has_expenses ? (
              <Button
                type="button"
                variant="outline"
                className="min-h-cible rounded-champ px-5 text-corps font-bold"
                disabled={update.isPending}
                onClick={() => update.mutate({ hidden: !category.hidden })}
              >
                {category.hidden ? t.showType : t.hideType}
              </Button>
            ) : (
              canRemove && (
                <Button
                  type="button"
                  variant="outline"
                  className="min-h-cible rounded-champ px-5 text-corps font-bold"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate()}
                >
                  {t.removeType}
                </Button>
              )
            )}
          </div>
        </form>
      )}
    </li>
  );
}
