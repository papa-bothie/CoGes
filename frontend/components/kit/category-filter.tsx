"use client";

import { ChevronDown, Search, X } from "lucide-react";
import { useId, useMemo, useState, type ReactNode } from "react";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { matchesText } from "@/lib/fold-text";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

import { RUBRIQUE_CLASSES, type Rubrique } from "./rubrique";

const t = labels.kit.categoryFilter;

/** Une recherche dans la liste à partir de ce nombre de catégories. */
export const CATEGORY_SEARCH_FROM = 8;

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

/**
 * « Catégorie ▾ » (prompt 50, bloc F, ADR 0150) : les catégories quittent la ligne des
 * filtres et s'ouvrent dans une liste, avec une recherche dès 8 catégories et les
 * sous-catégories rangées sous leur parent. Choisie, elle s'affiche « Catégorie : Boissons »
 * suivie d'une croix qui l'enlève.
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
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const searchId = useId();
  const rows = useMemo(() => categoryRows(categories), [categories]);
  const chosen = rows.find((row) => row.category.id === value);
  const searching = rows.length >= CATEGORY_SEARCH_FROM;
  const shown = typed.trim() ? rows.filter((row) => matchesText(row.path, typed)) : rows;

  const pick = (next: string | null) => {
    onChange(next);
    setOpen(false);
    setTyped("");
  };

  const pill = cn(
    "inline-flex min-h-cible items-center gap-2 rounded-full border-2 px-[18px] text-corps font-bold outline-none",
    "focus-visible:ring-3 focus-visible:ring-ring/50",
  );

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) setTyped("");
        }}
      >
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label={chosen ? t.change(chosen.path) : undefined}
            className={cn(
              pill,
              chosen
                ? RUBRIQUE_CLASSES[rubrique].picked
                : "border-input bg-card text-foreground hover:bg-voile",
            )}
          >
            <span className="max-w-[60vw] truncate">
              {chosen ? t.chosen(chosen.path) : t.button}
            </span>
            <ChevronDown className="size-4 shrink-0" aria-hidden />
          </button>
        </PopoverTrigger>
        <PopoverContent
          aria-label={t.dialog}
          className="flex max-h-[min(70vh,420px)] w-[min(92vw,340px)] flex-col gap-1 p-2"
        >
          {searching && (
            <div className="relative">
              <label htmlFor={searchId} className="sr-only">
                {t.search}
              </label>
              <Search
                className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
                aria-hidden
              />
              <input
                id={searchId}
                type="search"
                autoComplete="off"
                autoFocus
                placeholder={t.search}
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                className="min-h-cible w-full rounded-champ border-2 border-input bg-card pr-3 pl-9 text-corps outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
              />
            </div>
          )}
          <ul className="flex-1 overflow-y-auto" aria-label={t.dialog}>
            {!typed.trim() && (
              <li>
                <OptionButton selected={value === null} onClick={() => pick(null)} depth={0}>
                  {t.all}
                </OptionButton>
              </li>
            )}
            {shown.length === 0 ? (
              <li className="px-3 py-3 text-corps text-muted-foreground" role="status">
                {t.none}
              </li>
            ) : (
              shown.map((row) => (
                <li key={row.category.id}>
                  <OptionButton
                    selected={row.category.id === value}
                    onClick={() => pick(row.category.id)}
                    depth={typed.trim() ? 0 : row.depth}
                  >
                    {typed.trim() ? row.path : row.category.name}
                  </OptionButton>
                </li>
              ))
            )}
          </ul>
        </PopoverContent>
      </Popover>
      {chosen && (
        <button
          type="button"
          onClick={() => pick(null)}
          aria-label={t.clear(chosen.path)}
          className={cn(
            "inline-flex size-12 items-center justify-center rounded-full border-2 border-input bg-card text-foreground outline-none hover:bg-voile",
            "focus-visible:ring-3 focus-visible:ring-ring/50",
          )}
        >
          <X className="size-5" aria-hidden />
        </button>
      )}
    </div>
  );
}

function OptionButton({
  selected,
  depth,
  onClick,
  children,
}: {
  selected: boolean;
  depth: number;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      style={{ paddingLeft: `${12 + depth * 20}px` }}
      className={cn(
        "flex min-h-cible w-full items-center rounded-mini pr-3 text-left text-corps outline-none",
        "hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50",
        selected && "bg-muted font-bold",
        depth > 0 && "text-muted-foreground",
      )}
    >
      {children}
    </button>
  );
}
