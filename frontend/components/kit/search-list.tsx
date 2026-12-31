"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, Loader2, Search } from "lucide-react";
import { useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { fieldClasses, type Rubrique } from "@/components/kit/rubrique";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { matchesText } from "@/lib/fold-text";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

/**
 * Une recherche en haut d'une longue liste de choix (prompt 50, bloc R, ADR 0150) : le seul
 * composant de l'application pour choisir dans plus de 10 lignes.
 *
 * - Sans accent ni majuscule : une liste déjà chargée (`items`) se filtre à l'écran par
 *   `matchesText` ; une liste paginée (`search`) cherche sur le serveur, qui plie aussi
 *   (révision 0061).
 * - Clavier : flèches, Début, Fin, Entrée pour choisir, Échap pour fermer (surgissante) ou
 *   vider (en ligne). Motif ARIA « combobox » + « listbox », nom accessible obligatoire.
 * - « Aucun résultat » quand rien ne correspond. Lignes de 48 px.
 * - `inline` : le champ et la liste toujours visibles (à la place d'un menu déroulant) ;
 *   `resultsWhileTyping` : au-dessus d'une rangée de puces gardée entière, les résultats
 *   seulement pendant la frappe ; sinon la liste s'ouvre sous le champ (ajouter un article).
 */
/** Au-delà de ce nombre de lignes, une liste de choix a sa recherche (ADR 0150). */
export const LONG_LIST = 10;

/** EAN-8 à GTIN-14 : ce que tape une douchette. */
const BARCODE = /^\d{8,14}$/;

type Source<T> =
  | { items: readonly T[]; itemText: (item: T) => string; search?: never; queryKey?: never }
  | {
      search: (text: string) => Promise<readonly T[]>;
      queryKey: readonly unknown[];
      items?: never;
      itemText?: never;
    };

export function SearchList<T>({
  label,
  placeholder,
  itemKey,
  renderItem,
  onSelect,
  selectedKey = null,
  emptyText = labels.combobox.noResult,
  disabled = false,
  clearOnSelect = true,
  inline = false,
  resultsWhileTyping = false,
  rubrique = "stock",
  onCode,
  className,
  ...source
}: Source<T> & {
  /** Nom accessible du champ et de la liste. */
  label: string;
  placeholder?: string;
  itemKey: (item: T) => string;
  renderItem: (item: T) => ReactNode;
  onSelect: (item: T) => void;
  /** Le choix en cours (en ligne) : coché dans la liste. */
  selectedKey?: string | null;
  emptyText?: string;
  disabled?: boolean;
  clearOnSelect?: boolean;
  inline?: boolean;
  /**
   * En ligne, au-dessus d'une rangée de puces qui reste entière : la liste des résultats ne
   * paraît que pendant la frappe (la rangée reste le choix d'un appui).
   */
  resultsWhileTyping?: boolean;
  rubrique?: Rubrique;
  /**
   * Une douchette tape un code-barres puis Entrée : il part ici, sans attendre la recherche
   * (les résultats affichés seraient ceux de la frappe d'avant).
   */
  onCode?: (code: string) => void;
  className?: string;
}) {
  const id = useId();
  const listId = `${id}-list`;
  const inputRef = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const term = useDebouncedValue(text.trim());
  const shown = inline ? !resultsWhileTyping || text.trim() !== "" : open;

  const remote = useQuery({
    queryKey: [...(source.queryKey ?? ["search-list"]), term],
    queryFn: () => source.search!(term),
    enabled: Boolean(source.search) && shown,
    staleTime: 10_000,
  });
  const local = source.items;
  const itemText = source.itemText;
  const results = useMemo(
    () =>
      local && itemText
        ? local.filter((item) => matchesText(itemText(item), text))
        : (remote.data ?? []),
    [local, itemText, text, remote.data],
  );
  const pending = Boolean(source.search) && remote.isPending;
  const current = Math.min(active, Math.max(results.length - 1, 0));

  const choose = (item: T) => {
    onSelect(item);
    if (clearOnSelect) setText("");
    if (!inline) setOpen(false);
    inputRef.current?.focus();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const last = Math.max(results.length - 1, 0);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setOpen(true);
      setActive(Math.min(current + 1, last));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive(Math.max(current - 1, 0));
    } else if (event.key === "Home" && shown) {
      event.preventDefault();
      setActive(0);
    } else if (event.key === "End" && shown) {
      event.preventDefault();
      setActive(last);
    } else if (event.key === "Enter" && onCode && BARCODE.test(text.trim())) {
      event.preventDefault();
      setText("");
      setOpen(false);
      onCode(text.trim());
    } else if (event.key === "Enter" && shown && results[current]) {
      event.preventDefault();
      choose(results[current]);
    } else if (event.key === "Escape") {
      if (inline) setText("");
      else setOpen(false);
    }
  };

  const activeKey = shown && results[current] ? `${id}-${itemKey(results[current])}` : undefined;

  return (
    <div className={cn("relative", className)}>
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <Search
        className="pointer-events-none absolute top-6 left-4 size-5 -translate-y-1/2 text-muted-foreground"
        aria-hidden
      />
      <input
        ref={inputRef}
        id={id}
        type="text"
        role="combobox"
        aria-expanded={shown}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={activeKey}
        autoComplete="off"
        placeholder={placeholder ?? label}
        value={text}
        disabled={disabled}
        onChange={(event) => {
          setText(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
        className={cn(fieldClasses(rubrique), "min-h-12 w-full pr-4 pl-12 text-corps")}
      />
      {shown && (
        <ul
          id={listId}
          role="listbox"
          aria-label={label}
          className={cn(
            "mt-1 max-h-72 w-full overflow-auto rounded-champ border border-border bg-popover p-1 text-popover-foreground",
            !inline && "absolute z-30 shadow-md",
          )}
        >
          {pending ? (
            // Une liste de choix ne contient que des options : les messages en sont, inactives.
            <li
              role="option"
              aria-disabled="true"
              aria-selected="false"
              className="flex min-h-12 items-center gap-2 px-3 text-muted-foreground"
            >
              <Loader2 className="size-4 animate-spin" aria-hidden />
              {labels.table.loading}
            </li>
          ) : results.length === 0 ? (
            <li
              role="option"
              aria-disabled="true"
              aria-selected="false"
              className="flex min-h-12 items-center px-3 text-muted-foreground"
            >
              {emptyText}
            </li>
          ) : (
            results.map((item, index) => {
              const key = itemKey(item);
              const picked = selectedKey === key;
              return (
                <li
                  key={key}
                  id={`${id}-${key}`}
                  role="option"
                  aria-selected={inline ? picked : index === current}
                  // `mousedown` plutôt que `click` : le `blur` du champ fermerait la liste avant.
                  onMouseDown={(event) => {
                    event.preventDefault();
                    if (!disabled) choose(item);
                  }}
                  onMouseEnter={() => setActive(index)}
                  className={cn(
                    "flex min-h-12 cursor-pointer items-center gap-2 rounded-mini px-3",
                    index === current && "bg-muted",
                    picked && "font-bold",
                  )}
                >
                  <span className="min-w-0 flex-1">{renderItem(item)}</span>
                  {picked && <Check className="size-5 shrink-0" aria-hidden />}
                </li>
              );
            })
          )}
        </ul>
      )}
    </div>
  );
}
