"use client";

import { useEffect, useRef, useState } from "react";

import { useDebouncedValue } from "@/hooks/use-debounced-value";
import type { useTableParams } from "@/hooks/use-table-params";

/**
 * Le champ de recherche d'une liste, recopié dans l'adresse après 300 ms de silence.
 *
 * La recherche part dans l'adresse quand le **texte tapé** change, jamais quand l'adresse
 * change seule : en ouvrant une fiche juste après la frappe, l'adresse perd `search` avant
 * que la liste ne disparaisse, et la remettre ramenait à la liste (constat du 19 décembre
 * 2026, ADR 0150).
 */
export function useSearchText(table: ReturnType<typeof useTableParams>) {
  const [text, setText] = useState(table.search);
  const term = useDebouncedValue(text.trim());
  const sent = useRef(term);
  const { search, setSearch } = table;
  useEffect(() => {
    if (term === sent.current) return;
    sent.current = term;
    if (term !== search) setSearch(term);
  }, [term, search, setSearch]);
  return [text, setText] as const;
}
