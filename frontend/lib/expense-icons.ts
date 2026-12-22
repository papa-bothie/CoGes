import {
  Droplet,
  Ellipsis,
  House,
  Megaphone,
  Receipt,
  Shield,
  ShoppingBag,
  Smartphone,
  Truck,
  User,
  Utensils,
  Wrench,
  Zap,
  type LucideIcon,
} from "lucide-react";

import type { Schemas } from "@/lib/api/schema";

export type ExpenseIconKey = Schemas["ExpenseIcon"];

/**
 * Icônes qu'on peut choisir pour un type de dépense (prompt 51, bloc D, ADR 0151), dans
 * l'ordre de la grille de « Gérer les types de dépenses ». Le catalogue est fermé : le
 * serveur refuse toute autre clé.
 */
export const EXPENSE_ICONS: Readonly<Record<ExpenseIconKey, LucideIcon>> = {
  house: House,
  zap: Zap,
  droplet: Droplet,
  truck: Truck,
  user: User,
  smartphone: Smartphone,
  wrench: Wrench,
  receipt: Receipt,
  shopping_bag: ShoppingBag,
  utensils: Utensils,
  megaphone: Megaphone,
  shield: Shield,
  ellipsis: Ellipsis,
};

export const EXPENSE_ICON_KEYS = Object.keys(EXPENSE_ICONS) as ExpenseIconKey[];

/**
 * Icône d'un type de dépense (maquette 20) **déduite de son nom** quand aucune n'a été
 * choisie (ADR 0073). Un nom inattendu reçoit « … ».
 */
const RULES: readonly [RegExp, LucideIcon][] = [
  [/loyer|bail|location/, House],
  [/[ée]lectricit|courant|senelec|lumi[eè]re/, Zap],
  [/\beau\b|sen.?eau|sde\b/, Droplet],
  [/transport|taxi|carburant|essence|livraison|voiture/, Truck],
  [/salaire|paie|employ|personnel/, User],
  [/t[ée]l[ée]phone|internet|cr[ée]dit|forfait|wifi/, Smartphone],
  [/r[ée]paration|entretien|travaux|maintenance/, Wrench],
  [/taxe|imp[oô]t|patente|douane|tva/, Receipt],
];

export function expenseIcon(name: string, icon?: ExpenseIconKey | null): LucideIcon {
  if (icon) return EXPENSE_ICONS[icon];
  const key = name.toLocaleLowerCase("fr-FR");
  return RULES.find(([pattern]) => pattern.test(key))?.[1] ?? Ellipsis;
}
