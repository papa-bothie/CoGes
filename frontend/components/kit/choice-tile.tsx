"use client";

import type { LucideIcon } from "lucide-react";
import { RadioGroup } from "radix-ui";

import { cn } from "@/lib/utils";

import { RUBRIQUE_CLASSES, type Rubrique } from "./rubrique";

export type TileChoice<T extends string> = { value: T; label: string; icon: LucideIcon };

/**
 * Tuiles de choix avec icône (maquette 10 « Pourquoi ? », 20 catégories de dépense) :
 * grille de cases de 104 px, icône au-dessus du libellé (`compacte` : sur une ligne, 48 px) ; la case choisie prend la teinte de
 * la rubrique. Groupe radio.
 */
export function ChoiceTiles<T extends string>({
  label,
  value,
  onValueChange,
  choices,
  rubrique = "stock",
  size = "grande",
  className,
}: {
  label: string;
  value: T | undefined;
  onValueChange: (value: T) => void;
  choices: readonly TileChoice<T>[];
  rubrique?: Rubrique;
  /** `compacte` : icône et nom sur une ligne, 48 px de haut (formulaire de dépense). */
  size?: "grande" | "compacte";
  className?: string;
}) {
  const compact = size === "compacte";
  return (
    <RadioGroup.Root
      aria-label={label}
      value={value ?? ""}
      onValueChange={(next) => onValueChange(next as T)}
      className={cn("grid grid-cols-[repeat(auto-fill,minmax(140px,1fr))] gap-2.5", className)}
    >
      {choices.map((choice) => (
        <RadioGroup.Item
          key={choice.value}
          value={choice.value}
          className={cn(
            compact
              ? "flex min-h-cible items-center gap-2 rounded-champ border-2 px-3 py-1.5 text-left text-corps leading-tight font-bold transition-colors"
              : "flex min-h-[104px] flex-col items-center justify-center gap-2 rounded-bouton border-2 p-2.5 text-center text-corps font-bold transition-colors",
            "outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
            choice.value === value
              ? RUBRIQUE_CLASSES[rubrique].picked
              : "border-input bg-card text-foreground hover:bg-voile",
          )}
        >
          <choice.icon className={compact ? "size-5 shrink-0" : "size-7"} aria-hidden />
          {choice.label}
        </RadioGroup.Item>
      ))}
    </RadioGroup.Root>
  );
}
