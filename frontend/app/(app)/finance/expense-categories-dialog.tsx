"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Pencil } from "lucide-react";
import { createElement, useEffect, useState } from "react";
import { toast } from "sonner";

import { FieldError } from "@/components/field-error";
import { ChoiceGroup } from "@/components/kit/choice-group";
import { fieldClasses } from "@/components/kit/rubrique";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Can, usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import type { Schemas } from "@/lib/api/schema";
import {
  EXPENSE_ICON_KEYS,
  EXPENSE_ICONS,
  expenseIcon,
  type ExpenseIconKey,
} from "@/lib/expense-icons";
import { labels } from "@/lib/labels";
import { UNDO_DURATION_MS } from "@/lib/undo-toast";
import { cn } from "@/lib/utils";

type Category = Schemas["ExpenseCategoryRead"];
type Kind = Schemas["ExpenseKind"];

/** Familles de charges, fixes ou variables (§ 8.6). Une catégorie n'est pas une écriture. */
export function ExpenseCategoriesDialog({
  open,
  onOpenChange,
  categories,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  categories: readonly Category[];
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Kind>("fixed");
  const [error, setError] = useState<string | null>(null);
  const [removed, setRemoved] = useState<Category | null>(null);
  const t = labels.finance.expenses;
  const queryKey = queryKeys.expenseCategories.all;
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
  // Le message « Annuler » vit dans la fenêtre : un toast passerait sous elle, hors d'atteinte
  // au doigt (ADR 0151). Même texte et même durée que `showUndo` (ADR 0150).
  useEffect(() => {
    if (!removed) return;
    const timer = window.setTimeout(() => setRemoved(null), UNDO_DURATION_MS);
    return () => window.clearTimeout(timer);
  }, [removed]);

  const create = useMutation({
    meta: { toastError: false },
    mutationFn: (body: Schemas["ExpenseCategoryCreate"]) =>
      unwrap(api.POST("/api/v1/expense-categories", { body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.expenseCategories.all });
      toast.success(t.categoryCreated);
      setName("");
      setError(null);
    },
    onError: (caught) => setError(errorMessage(caught)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t.categoriesTitle}</DialogTitle>
          <DialogDescription>{t.categoryKindHint}</DialogDescription>
        </DialogHeader>
        {categories.length === 0 ? (
          <p className="text-corps text-muted-foreground">{t.noCategories}</p>
        ) : (
          <ul aria-label={t.categoriesTitle} className="max-h-[50dvh] overflow-y-auto">
            {categories.map((category) => (
              <CategoryRow key={category.id} category={category} onRemoved={setRemoved} />
            ))}
          </ul>
        )}
        <div role="status" aria-live="polite">
          {removed && (
            <div className="flex min-h-cible items-center justify-between gap-3 rounded-champ bg-voile px-4 py-2 font-bold">
              {t.typeRemoved(removed.name)}
              <Button
                type="button"
                variant="outline"
                disabled={restore.isPending}
                onClick={() => restore.mutate(removed)}
              >
                {labels.kit.undo}
              </Button>
            </div>
          )}
        </div>
        <Can permission="expenses:create">
          <form
            className="flex flex-col gap-5 border-t border-filet pt-5"
            noValidate
            onSubmit={(event) => {
              event.preventDefault();
              if (!name.trim()) {
                setError(labels.validation.required);
                return;
              }
              create.mutate({ name: name.trim(), kind });
            }}
          >
            <div>
              <label htmlFor="category-name" className="mb-2 block text-libelle">
                {t.categoryName}
              </label>
              <input
                id="category-name"
                value={name}
                maxLength={120}
                autoComplete="off"
                aria-invalid={error ? true : undefined}
                onChange={(event) => setName(event.target.value)}
                className={cn(fieldClasses("depenses"), "min-h-[58px] px-4 text-[19px]")}
              />
            </div>
            <div>
              <p className="mb-2 text-libelle">{t.categoryKind}</p>
              <ChoiceGroup
                label={t.categoryKind}
                rubrique="depenses"
                value={kind}
                onValueChange={setKind}
                choices={[
                  { value: "fixed", label: t.kind.fixed },
                  { value: "variable", label: t.kind.variable },
                ]}
              />
            </div>
            <FieldError message={error} />
            <Button type="submit" variant="depenses" size="standard" disabled={create.isPending}>
              {create.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t.addCategory}
            </Button>
          </form>
        </Can>
      </DialogContent>
    </Dialog>
  );
}

/**
 * Une ligne de « Gérer les types de dépenses » (prompt 51, bloc D, ADR 0151) : renommer et
 * choisir l'icône ; « Cacher » ou « Remontrer » un type qui a des dépenses ; « Retirer »
 * celui qui n'en a jamais eu, avec « Annuler » pendant 6 secondes dans la fenêtre.
 */
function CategoryRow({
  category,
  onRemoved,
}: {
  category: Category;
  onRemoved: (category: Category) => void;
}) {
  const queryClient = useQueryClient();
  const canEdit = usePermission("expenses:update");
  const canRemove = usePermission("expenses:delete");
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(category.name);
  const [icon, setIcon] = useState<ExpenseIconKey | null>(category.icon ?? null);
  const [error, setError] = useState<string | null>(null);
  const t = labels.finance.expenses;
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
        toast.success(t.typeSaved);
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
    <li className="border-t border-filet py-2 text-corps first:border-t-0">
      <div className="flex min-h-cible flex-wrap items-center gap-3">
        <span
          aria-hidden
          className="flex size-10 shrink-0 items-center justify-center rounded-mini bg-depenses-teinte text-depenses-encre"
        >
          {createElement(expenseIcon(category.name, category.icon), { className: "size-5" })}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-bold">{category.name}</span>
          {category.hidden && (
            <span className="block text-petit text-muted-foreground">{t.hiddenHint}</span>
          )}
        </span>
        <Badge variant="neutral">{t.kind[category.kind]}</Badge>
        {category.hidden && <Badge variant="neutral">{t.hiddenBadge}</Badge>}
        {canEdit && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={t.editType(category.name)}
            aria-expanded={editing}
            onClick={() => setEditing((value) => !value)}
          >
            <Pencil aria-hidden />
          </Button>
        )}
      </div>
      {editing && (
        <form
          noValidate
          className="mt-3 flex flex-col gap-3 rounded-champ bg-voile p-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (!name.trim()) {
              setError(labels.validation.required);
              return;
            }
            update.mutate({ name: name.trim(), icon });
          }}
        >
          <div>
            <label htmlFor={`type-${category.id}`} className="mb-1.5 block text-petit font-bold">
              {t.newName}
            </label>
            <input
              id={`type-${category.id}`}
              value={name}
              maxLength={120}
              autoComplete="off"
              onChange={(event) => setName(event.target.value)}
              className={cn(fieldClasses("depenses"), "min-h-cible px-4 text-corps")}
            />
          </div>
          <fieldset>
            <legend className="mb-1.5 text-petit font-bold">{t.typeIcon}</legend>
            <div className="flex flex-wrap gap-1.5">
              {EXPENSE_ICON_KEYS.map((key) => {
                const Choice = EXPENSE_ICONS[key];
                const picked = icon === key;
                return (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={picked}
                    aria-label={t.iconNames[key]}
                    title={t.iconNames[key]}
                    onClick={() => setIcon(picked ? null : key)}
                    className={cn(
                      "flex size-12 items-center justify-center rounded-mini border-2 outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
                      picked
                        ? "border-depenses bg-depenses-teinte text-depenses-encre"
                        : "border-input bg-card",
                    )}
                  >
                    <Choice className="size-5" aria-hidden />
                  </button>
                );
              })}
            </div>
          </fieldset>
          <FieldError message={error} />
          <div className="flex flex-wrap gap-2.5">
            <Button type="submit" variant="depenses" size="standard" disabled={update.isPending}>
              {update.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t.saveType}
            </Button>
            {category.has_expenses ? (
              <Button
                type="button"
                variant="outline"
                size="standard"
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
                  size="standard"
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
