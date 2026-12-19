import { formatQty, formatQtyWithUnit } from "@/lib/format";
import { labels } from "@/lib/labels";

type Unit = keyof typeof labels.units;

/**
 * Les unités de « Vendu par », dans l'ordre de la liste. Codes du `CHECK`
 * `products_unit_check` (révisions 0015 et 0060).
 */
export const UNIT_ORDER = [
  "piece",
  "sac",
  "kg",
  "litre",
  "carton",
  "paquet",
  "bouteille",
  "seau",
  "metre",
  "m2",
  "m3",
] as const satisfies readonly Unit[];

/**
 * Ce qui se mesure accepte trois décimales ; tout le reste se compte (ADR 0150). Même
 * règle que le serveur (`backend/app/core/units.py`, comparée par un test).
 */
export const DECIMAL_UNITS: ReadonlySet<string> = new Set(["kg", "litre", "metre", "m2", "m3"]);

/** Vrai pour pièce, carton, paquet, sac, bouteille, seau. Inconnue : rien n'est imposé. */
export function isCountedUnit(unit: string | null | undefined): boolean {
  return !!unit && unit in labels.units && !DECIMAL_UNITS.has(unit);
}

/**
 * Pavé du téléphone pour une quantité : la virgule seulement pour ce qui se mesure. Sans
 * unité connue (rien de choisi), le pavé à virgule, qui ne bloque rien.
 */
export function quantityInputMode(unit: string | null | undefined): "numeric" | "decimal" {
  return isCountedUnit(unit) ? "numeric" : "decimal";
}

/** « 2,5 » pour un seau : la quantité ne convient pas à l'unité. */
export function fitsUnit(value: string, unit: string | null | undefined): boolean {
  if (!isCountedUnit(unit)) return true;
  const number = Number(value.replace(",", ".").trim());
  return !Number.isFinite(number) || Number.isInteger(number);
}

/** « 2 sacs », « 1 bouteille », « 40 kg » : la quantité et son unité accordée. */
export function qtyWithUnit(value: string, unit: string): string {
  if (!unit) return formatQty(value);
  if (!(unit in labels.units)) return `${formatQtyWithUnit(value, unit, unit)}`;
  const known = unit as Unit;
  return formatQtyWithUnit(value, labels.units[known], labels.unitsPlural[known]);
}

/**
 * Quantité d'une ligne de ticket, de facture ou de devis (ADR 0112, prompt 50) : « 12,5 m² »,
 * « 3 seaux », « 2 kg » ; la pièce garde la quantité seule (« 4 »). Même règle que les PDF
 * du serveur (`document_qty` de `backend/app/core/display.py`).
 */
export function documentQty(value: string, unit: string): string {
  return !unit || unit === "piece" ? formatQty(value) : qtyWithUnit(value, unit);
}

/**
 * Numéro d'une pièce tel que la maquette v2 le montre : « Vente n° 1044 » pour V-001044. Le
 * numéro complet reste celui de l'API, des exports et de la recherche (qui accepte les deux).
 */
export function displayNumber(documentNo: string): string {
  const match = /^[A-Z]+-0*(\d+)$/.exec(documentNo);
  return match?.[1] ?? documentNo;
}
