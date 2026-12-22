"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useMemo, useState } from "react";

import { Dropdown, DropdownAction, type DropdownOption } from "@/components/kit/dropdown";
import { fieldClasses } from "@/components/kit/rubrique";
import { Button } from "@/components/ui/button";
import { usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { flattenTree, useCategories } from "@/lib/api/queries/categories";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

const t = labels.products.newForm;

/**
 * « Catégorie » d'un article (prompt 51, bloc L, ADR 0151), à la création comme à la
 * modification : une liste déroulante avec recherche, les sous-catégories sous leur parent,
 * « Sans catégorie » en tête et « + Nouvelle catégorie » en bas. La catégorie nouvelle se
 * crée sur place, sans quitter le formulaire, et devient le choix.
 */
export function CategoryField({
  value,
  onChange,
  id,
}: {
  value: string | null;
  onChange: (next: string | null) => void;
  id?: string;
}) {
  const queryClient = useQueryClient();
  const categories = useCategories();
  const canCreate = usePermission("categories:create");
  const nameId = useId();
  const [name, setName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // La catégorie créée ici, montrée avant que la liste soit relue.
  const [created, setCreated] = useState<{ id: string; name: string } | null>(null);

  const options = useMemo<DropdownOption[]>(() => {
    const rows = flattenTree(categories.data ?? []).map((node) => ({
      value: node.id,
      label: node.name,
      depth: node.depth,
      path: node.path,
    }));
    return created && !rows.some((row) => row.value === created.id)
      ? [...rows, { value: created.id, label: created.name }]
      : rows;
  }, [categories.data, created]);

  const create = useMutation({
    meta: { toastError: false },
    mutationFn: (shelf: string) =>
      unwrap(api.POST("/api/v1/categories", { body: { name: shelf } })),
    onSuccess: (category) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.categories.all });
      setCreated({ id: category.id, name: category.name });
      onChange(category.id);
      setName(null);
      setError(null);
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  const submit = () => {
    if (name?.trim() && !create.isPending) create.mutate(name.trim());
  };

  return (
    <div>
      <Dropdown
        id={id}
        label={t.shelf}
        searchLabel={labels.kit.categoryFilter.search}
        value={value}
        options={options}
        emptyOption={labels.products.noCategory}
        onChange={onChange}
        footer={
          canCreate
            ? (close) => (
                <DropdownAction
                  onClick={() => {
                    close();
                    setName("");
                  }}
                >
                  {t.newShelf}
                </DropdownAction>
              )
            : undefined
        }
      />
      {name !== null && (
        <div className="mt-2.5 flex flex-wrap items-end gap-2.5">
          <div className="min-w-60 flex-1 space-y-1.5">
            <label htmlFor={nameId} className="block text-petit font-bold">
              {t.newShelfName}
            </label>
            <input
              id={nameId}
              autoFocus
              value={name}
              maxLength={120}
              aria-invalid={Boolean(error) || undefined}
              aria-describedby={error ? `${nameId}-error` : undefined}
              onChange={(event) => setName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  submit();
                }
              }}
              className={cn(fieldClasses("stock"), "min-h-cible px-4 text-corps")}
            />
          </div>
          <Button
            type="button"
            variant="secondaire"
            disabled={!name.trim() || create.isPending}
            onClick={submit}
          >
            {t.addShelf}
          </Button>
          <Button type="button" variant="ghost" onClick={() => setName(null)}>
            {labels.common.cancel}
          </Button>
          {error && (
            <p id={`${nameId}-error`} role="alert" className="w-full text-petit text-destructive">
              {error}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
