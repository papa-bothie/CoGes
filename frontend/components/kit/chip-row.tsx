"use client";

import { useLayoutEffect, useRef, type ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * Une ligne de puces qui ne passe jamais à la ligne (prompt 50, bloc F, ADR 0150) : sur
 * téléphone, elle défile de côté. Au chargement, la puce choisie (`aria-pressed`) est
 * ramenée dans la vue, sans faire défiler la page.
 */
export function ChipRow({
  label,
  selected,
  children,
  className,
}: {
  label: string;
  /** La valeur choisie : la puce n'est recentrée qu'au chargement et quand elle change. */
  selected: string;
  children: ReactNode;
  className?: string;
}) {
  const row = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = row.current;
    const chosen = element?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!element || !chosen) return;
    const start = chosen.offsetLeft - element.offsetLeft;
    const end = start + chosen.offsetWidth;
    if (start < element.scrollLeft) element.scrollLeft = Math.max(0, start - 16);
    else if (end > element.scrollLeft + element.clientWidth)
      element.scrollLeft = end - element.clientWidth + 16;
  }, [selected]);
  return (
    <div
      ref={row}
      role="group"
      aria-label={label}
      className={cn(
        // Marges internes : l'anneau de focus des puces n'est pas rogné par le défilement.
        "-mx-1 flex [scrollbar-width:thin] flex-nowrap gap-2 overflow-x-auto px-1 py-1",
        "[&>*]:shrink-0",
        className,
      )}
    >
      {children}
    </div>
  );
}
