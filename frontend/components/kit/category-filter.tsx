"use client";

import { useMemo } from "react";

import { labels } from "@/lib/labels";

import { Dropdown, type DropdownOption } from "./dropdown";
import { type Rubrique } from "./rubrique";

const t = labels.kit.categoryFilter;

export type CategoryOption = { id: string; name: string; parent_id?: string | null };

type Row = { category: CategoryOption; depth: number; path: string };

/**
 * Les catégories dans l'ordre de la liste : chaque parent, puis ses sous-catégories sous
 * lui (sans limite de profondeur). Une sous-catégorie dont le parent n'est pas dans la
 * liste se range au premier niveau.
 */
export function categoryRows(categories: readonly CategoryOption[]): Row[] {
  const ids = new Set(categories.map((category) => category.id));
  const children = new Map<string | null, CategoryOption[]>();
  for (const category of categories) {
    const parent = category.parent_id && ids.has(category.parent_id) ? category.parent_id : null;
    children.set(parent, [...(children.get(parent) ?? []), category]);
  }
  const rows: Row[] = [];
  const seen = new Set<string>();
  const walk = (parent: string | null, depth: number, prefix: string) => {
    const level = [...(children.get(parent) ?? [])].sort((a, b) =>
      a.name.localeCompare(b.name, "fr"),
    );
    for (const category of level) {
      if (seen.has(category.id)) continue;
      seen.add(category.id);
      const path = prefix ? `${prefix} › ${category.name}` : category.name;
      rows.push({ category, depth, path });
      walk(category.id, depth + 1, path);
    }
  };
  walk(null, 0, "");
  return rows;
}

/** Les catégories en choix d'une liste déroulante : parent puis sous-catégories. */
export function categoryOptions(categories: readonly CategoryOption[]): DropdownOption[] {
  return categoryRows(categories).map((row) => ({
    value: row.category.id,
    label: row.category.name,
    depth: row.depth,
    path: row.path,
  }));
}

/**
 * « Catégorie ▾ » (prompt 50, bloc F, ADR 0150) : les catégories quittent la ligne des
 * filtres et s'ouvrent dans une liste, avec une recherche dès 8 catégories et les
 * sous-catégories rangées sous leur parent. Choisie, elle s'affiche « Catégorie : Boissons »
 * suivie d'une croix qui l'enlève. Repose sur la liste déroulante partagée (ADR 0151).
 */
export function CategoryFilter({
  categories,
  value,
  onChange,
  rubrique = "stock",
}: {
  categories: readonly CategoryOption[];
  value: string | null;
  onChange: (next: string | null) => void;
  rubrique?: Rubrique;
}) {
  const options = useMemo(() => categoryOptions(categories), [categories]);
  return (
    <Dropdown
      variant="filter"
      label={t.button}
      searchLabel={t.search}
      value={value}
      options={options}
      emptyOption={t.all}
      onChange={onChange}
      rubrique={rubrique}
    />
  );
}
