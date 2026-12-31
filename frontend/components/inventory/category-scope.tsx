"use client";

import { X } from "lucide-react";
import { useId, useMemo } from "react";

import { FieldError } from "@/components/field-error";
import { categoryRows } from "@/components/kit/category-filter";
import { Chip } from "@/components/kit/chip";
import { SearchList } from "@/components/kit/search-list";
import { useCategories } from "@/lib/api/queries/categories";
import { labels } from "@/lib/labels";

const t = labels.stockCount.form;

/**
 * « Tout le stock » ou « Des catégories » : l'étendue d'un inventaire (ADR 0157) et de la
 * situation du stock à imprimer (ADR 0160). `null` : tout ; une liste : les catégories
 * choisies, dont le serveur prend aussi les sous-catégories.
 */
export function CategoryScope({
  label,
  value,
  onChange,
  error,
}: {
  label: string;
  value: string[] | null;
  onChange: (next: string[] | null) => void;
  error?: string;
}) {
  const id = useId();
  const categories = useCategories();
  const rows = useMemo(() => categoryRows(categories.data ?? []), [categories.data]);
  return (
    <div className="flex min-w-0 flex-col gap-2.5">
      <p id={id} className="text-libelle">
        {label}
      </p>
      <div role="group" aria-labelledby={id} className="flex flex-wrap gap-2.5">
        <Chip
          rubrique="stock"
          selected={value === null}
          aria-pressed={value === null}
          onClick={() => onChange(null)}
        >
          {t.all}
        </Chip>
        {rows.length > 0 && (
          <Chip
            rubrique="stock"
            selected={value !== null}
            aria-pressed={value !== null}
            onClick={() => onChange(value ?? [])}
          >
            {t.some}
          </Chip>
        )}
      </div>
      {value !== null && (
        <>
          {value.length > 0 && (
            <ul className="flex flex-wrap gap-2">
              {rows
                .filter((row) => value.includes(row.category.id))
                .map((row) => (
                  <li key={row.category.id}>
                    <Chip
                      rubrique="stock"
                      selected
                      aria-label={t.remove(row.path)}
                      onClick={() => onChange(value.filter((key) => key !== row.category.id))}
                    >
                      {row.path}
                      <X className="size-4" aria-hidden />
                    </Chip>
                  </li>
                ))}
            </ul>
          )}
          <SearchList
            inline
            label={t.pick}
            items={rows.filter((row) => !value.includes(row.category.id))}
            itemKey={(row) => row.category.id}
            itemText={(row) => row.path}
            renderItem={(row) => row.path}
            onSelect={(row) => onChange([...value, row.category.id])}
          />
          <FieldError message={error} />
        </>
      )}
    </div>
  );
}
