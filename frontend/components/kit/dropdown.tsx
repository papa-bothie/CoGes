"use client";

import { Check, ChevronDown, Search, X } from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { useIsPhone } from "@/hooks/use-is-phone";
import { foldText, matchesText } from "@/lib/fold-text";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

import { fieldClasses, RUBRIQUE_CLASSES, type Rubrique } from "./rubrique";

const t = labels.kit.dropdown;

/** Une recherche dans la liste à partir de ce nombre de choix (prompt 51, bloc L). */
export const DROPDOWN_SEARCH_FROM = 8;

/** Au-delà de ce nombre de choix, un groupe de puces devient une liste (ADR 0151). */
export const MAX_CHIPS = 4;

export type DropdownOption = {
  value: string;
  label: string;
  /** Rang sous un parent (sous-catégorie) : décalé dans la liste. */
  depth?: number;
  /** Texte cherché et montré pendant la recherche (« Boissons › Jus ») ; sinon `label`. */
  path?: string;
};

type Row = { key: string; value: string | null; text: string; depth: number };

/**
 * La liste déroulante de l'application (prompt 51, bloc L, ADR 0151) : un bouton qui montre
 * le choix, une liste qui s'ouvre, une recherche sans accent ni majuscule dès 8 choix.
 *
 * - Clavier : flèches, Début, Fin, Entrée pour choisir, Échap pour fermer, première lettre
 *   pour aller au choix suivant qui commence par elle. Motif ARIA « listbox ».
 * - Nom accessible : le libellé et le choix (« Vendu par : Sac »), `aria-expanded`.
 * - Sur téléphone, la liste s'ouvre en panneau du bas, à lignes de 56 px.
 * - `variant="field"` dans un formulaire (libellé au-dessus, bouton pleine largeur) ;
 *   `variant="filter"` sur une ligne de filtres (pilule « Type : Vente », croix pour retirer).
 * - `emptyOption` : le choix « rien » (`null`), en tête de liste (« Sans catégorie »,
 *   « Tous »).
 * - `footer` : une action sous la liste (« + Nouvelle catégorie »), qui reçoit `close`.
 */
export function Dropdown({
  label,
  value,
  options,
  onChange,
  emptyOption,
  placeholder,
  variant = "field",
  rubrique = "stock",
  footer,
  searchFrom = DROPDOWN_SEARCH_FROM,
  searchLabel,
  hideLabel = false,
  disabled = false,
  invalid = false,
  id: givenId,
  className,
}: {
  label: string;
  value: string | null;
  options: readonly DropdownOption[];
  onChange: (next: string | null) => void;
  emptyOption?: string;
  placeholder?: string;
  variant?: "field" | "filter";
  rubrique?: Rubrique;
  footer?: (close: () => void) => ReactNode;
  searchFrom?: number;
  /** Nom du champ de recherche (« Chercher une catégorie ») ; sinon tiré du libellé. */
  searchLabel?: string;
  hideLabel?: boolean;
  disabled?: boolean;
  invalid?: boolean;
  id?: string;
  className?: string;
}) {
  const autoId = useId();
  const id = givenId ?? autoId;
  const phone = useIsPhone();
  const [open, setOpen] = useState(false);

  const chosen = options.find((option) => option.value === value) ?? null;
  const chosenText = chosen ? chosen.label : value === null && emptyOption ? emptyOption : null;
  // En filtre, « rien » n'est pas un choix à nommer, et la sous-catégorie dit son parent.
  const filterText = chosen ? (chosen.path ?? chosen.label) : null;
  const shownText = variant === "filter" ? filterText : chosenText;
  const accessibleName = shownText ? t.named(label, shownText) : label;

  const close = () => setOpen(false);
  const pick = (next: string | null) => {
    onChange(next);
    setOpen(false);
  };

  const trigger = (
    <button
      type="button"
      id={id}
      disabled={disabled}
      aria-haspopup="listbox"
      aria-expanded={open}
      aria-label={accessibleName}
      onKeyDown={(event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          setOpen(true);
        }
      }}
      onClick={() => setOpen((was) => !was)}
      className={cn(
        variant === "field"
          ? cn(
              fieldClasses(rubrique),
              "flex min-h-cible w-full items-center justify-between gap-2 px-4 text-left text-corps",
            )
          : cn(
              "inline-flex min-h-cible items-center gap-2 rounded-full border-2 px-[18px] text-corps font-bold outline-none",
              "focus-visible:ring-3 focus-visible:ring-ring/50",
              chosen
                ? RUBRIQUE_CLASSES[rubrique].picked
                : "border-input bg-card text-foreground hover:bg-voile",
            ),
        invalid && "border-destructive",
        disabled && "opacity-50",
      )}
    >
      <span
        className={cn(
          "truncate",
          variant === "filter" && "max-w-[60vw]",
          variant === "field" && !chosenText && "text-muted-foreground",
        )}
      >
        {variant === "filter"
          ? filterText
            ? t.named(label, filterText)
            : label
          : (chosenText ?? placeholder ?? t.choose)}
      </span>
      <ChevronDown className="size-4 shrink-0" aria-hidden />
    </button>
  );

  const list = (
    <OptionList
      label={label}
      value={value}
      options={options}
      emptyOption={emptyOption}
      searchFrom={searchFrom}
      searchLabel={searchLabel ?? t.search(label)}
      phone={phone}
      onPick={pick}
      footer={footer?.(close)}
    />
  );

  return (
    <div className={cn(variant === "field" ? "space-y-1.5" : "flex items-center gap-2", className)}>
      {variant === "field" && (
        <label htmlFor={id} className={cn("block text-libelle", hideLabel && "sr-only")}>
          {label}
        </label>
      )}
      {phone ? (
        <>
          {trigger}
          <Sheet open={open} onOpenChange={setOpen}>
            <SheetContent
              side="bottom"
              aria-describedby={undefined}
              className="max-h-[85vh] gap-2 rounded-t-carte p-3 pt-4"
            >
              <SheetTitle className="px-2 pr-12 text-lg font-extrabold">{label}</SheetTitle>
              {list}
            </SheetContent>
          </Sheet>
        </>
      ) : (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>{trigger}</PopoverTrigger>
          <PopoverContent
            align="start"
            aria-label={label}
            className="flex max-h-[min(70vh,420px)] w-[max(var(--radix-popover-trigger-width),min(92vw,320px))] flex-col gap-1 p-2"
          >
            {list}
          </PopoverContent>
        </Popover>
      )}
      {variant === "filter" && chosen && (
        <button
          type="button"
          onClick={() => onChange(null)}
          aria-label={t.clear(label, filterText ?? chosen.label)}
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

function OptionList({
  label,
  value,
  options,
  emptyOption,
  searchFrom,
  searchLabel,
  phone,
  onPick,
  footer,
}: {
  label: string;
  value: string | null;
  options: readonly DropdownOption[];
  emptyOption?: string;
  searchFrom: number;
  searchLabel: string;
  phone: boolean;
  onPick: (next: string | null) => void;
  footer?: ReactNode;
}) {
  const id = useId();
  const listRef = useRef<HTMLUListElement>(null);
  const [typed, setTyped] = useState("");
  const searching = options.length >= searchFrom;
  const query = typed.trim();

  const rows = useMemo<Row[]>(() => {
    const all: Row[] = options.map((option) => ({
      key: option.value,
      value: option.value,
      text: query ? (option.path ?? option.label) : option.label,
      depth: query ? 0 : (option.depth ?? 0),
    }));
    const kept = query ? all.filter((row) => matchesText(row.text, query)) : all;
    return emptyOption && !query
      ? [{ key: "", value: null, text: emptyOption, depth: 0 }, ...kept]
      : kept;
  }, [options, emptyOption, query]);

  const selectedIndex = rows.findIndex((row) => row.value === value);
  const [active, setActive] = useState(Math.max(selectedIndex, 0));
  const current = Math.min(active, Math.max(rows.length - 1, 0));
  const optionId = (index: number) => `${id}-option-${index}`;

  useEffect(() => {
    const node = listRef.current?.querySelector<HTMLElement>(`#${CSS.escape(optionId(current))}`);
    node?.scrollIntoView?.({ block: "nearest" });
    // optionId ne dépend que de l'identifiant stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current]);

  const onKeyDown = (event: KeyboardEvent<HTMLElement>, fromSearch: boolean) => {
    const last = rows.length - 1;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive(Math.min(current + 1, last));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive(Math.max(current - 1, 0));
    } else if (event.key === "Home" && !fromSearch) {
      event.preventDefault();
      setActive(0);
    } else if (event.key === "End" && !fromSearch) {
      event.preventDefault();
      setActive(last);
    } else if (event.key === "Enter" || (event.key === " " && !fromSearch)) {
      event.preventDefault();
      const row = rows[current];
      if (row) onPick(row.value);
    } else if (!fromSearch && event.key.length === 1 && /\S/.test(event.key)) {
      // Première lettre : le choix suivant qui commence par elle, en boucle.
      const letter = foldText(event.key);
      for (let step = 1; step <= rows.length; step += 1) {
        const index = (current + step) % rows.length;
        if (foldText(rows[index]?.text ?? "").startsWith(letter)) {
          setActive(index);
          break;
        }
      }
    }
  };

  const activeId = rows.length > 0 ? optionId(current) : undefined;

  return (
    <>
      {searching && (
        <div className="relative">
          <label htmlFor={`${id}-search`} className="sr-only">
            {searchLabel}
          </label>
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <input
            id={`${id}-search`}
            type="search"
            role="combobox"
            aria-expanded
            aria-controls={`${id}-list`}
            aria-autocomplete="list"
            aria-activedescendant={activeId}
            autoComplete="off"
            autoFocus={!phone}
            placeholder={searchLabel}
            value={typed}
            onChange={(event) => {
              setTyped(event.target.value);
              setActive(0);
            }}
            onKeyDown={(event) => onKeyDown(event, true)}
            className="min-h-cible w-full rounded-champ border-2 border-input bg-card pr-3 pl-9 text-corps outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          />
        </div>
      )}
      <ul
        ref={listRef}
        id={`${id}-list`}
        role="listbox"
        aria-label={label}
        tabIndex={searching ? -1 : 0}
        autoFocus={!searching}
        aria-activedescendant={searching ? undefined : activeId}
        onKeyDown={(event) => onKeyDown(event, false)}
        className="min-h-0 flex-1 overflow-y-auto rounded-mini outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {rows.map((row, index) => {
          const selected = row.value === value;
          return (
            <li
              key={row.key}
              id={optionId(index)}
              role="option"
              aria-selected={selected}
              onClick={() => onPick(row.value)}
              onMouseMove={() => setActive(index)}
              style={{ paddingLeft: `${12 + row.depth * 20}px` }}
              className={cn(
                "flex cursor-pointer items-center justify-between gap-2 rounded-mini pr-3 text-left text-corps",
                phone ? "min-h-14" : "min-h-cible",
                index === current && "bg-voile",
                selected && "font-bold",
                row.depth > 0 && !selected && "text-muted-foreground",
              )}
            >
              <span>{row.text}</span>
              {selected && <Check className="size-4 shrink-0" aria-hidden />}
            </li>
          );
        })}
        {rows.length === 0 && (
          <li role="presentation" className="px-3 py-3 text-corps text-muted-foreground">
            <span role="status">{t.none}</span>
          </li>
        )}
      </ul>
      {footer && <div className="border-t border-border pt-1">{footer}</div>}
    </>
  );
}

/** Une action en bas d'une liste déroulante (« + Nouvelle catégorie »). */
export function DropdownAction({
  onClick,
  children,
}: {
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex min-h-cible w-full items-center gap-2 rounded-mini px-3 text-left text-corps font-bold outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      {children}
    </button>
  );
}
