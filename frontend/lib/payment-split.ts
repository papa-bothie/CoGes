/**
 * Paiement mixte (prompt 47, bloc M ; ADR 0141) : plusieurs moyens pour un même règlement.
 * Les montants sont des entiers (XOF) en `bigint`, jamais de flottant. Le serveur refait
 * chaque contrôle : ces règles ne servent qu'à refuser clairement avant l'envoi.
 */
import type { Schemas } from "@/lib/api/schema";

type Method = Schemas["PaymentMethod"];

export type SplitLine = { method: Method; amount: string };

/** « 4 lignes au plus » : la borne du serveur (`MAX_PAYMENT_PARTS`). */
export const MAX_SPLIT_LINES = 4;

/** L'ordre dans lequel « Ajouter un moyen » propose les moyens encore libres. */
export const SPLIT_METHODS: readonly Method[] = [
  "cash",
  "wave",
  "orange_money",
  "bank_transfer",
  "card",
  "cheque",
];

function digits(typed: string): bigint {
  return /^\d+$/.test(typed) ? BigInt(typed) : 0n;
}

export function splitTotal(lines: readonly SplitLine[]): bigint {
  return lines.reduce((sum, line) => sum + digits(line.amount), 0n);
}

/** Le premier moyen pas encore pris, ou `null` à 4 lignes ou quand tout est pris. */
export function nextMethod(lines: readonly SplitLine[]): Method | null {
  if (lines.length >= MAX_SPLIT_LINES) return null;
  return SPLIT_METHODS.find((method) => !lines.some((line) => line.method === method)) ?? null;
}

export type SplitError = "empty_line" | "duplicate" | "too_much" | "not_equal";

export type SplitCheck = {
  total: bigint;
  /** Ce qui reste à couvrir (jamais négatif ; 0 quand tout est couvert). */
  rest: bigint;
  error: SplitError | null;
};

/**
 * `target` : le total de la vente (somme ≤ total : le reste devient la dette) ou le
 * montant d'un encaissement (`exact` : la somme doit l'égaler).
 */
export function checkSplit(
  lines: readonly SplitLine[],
  target: bigint,
  { exact = false }: { exact?: boolean } = {},
): SplitCheck {
  const total = splitTotal(lines);
  const rest = target > total ? target - total : 0n;
  const result = (error: SplitError | null): SplitCheck => ({ total, rest, error });
  if (lines.some((line) => digits(line.amount) === 0n)) return result("empty_line");
  const methods = lines.map((line) => line.method);
  if (new Set(methods).size !== methods.length) return result("duplicate");
  if (total > target) return result("too_much");
  if (exact && total !== target) return result("not_equal");
  return result(null);
}

/** Les parts envoyées à l'API : montants en chaînes, dans l'ordre des lignes. */
export function splitParts(lines: readonly SplitLine[]): { method: Method; amount: string }[] {
  return lines.map((line) => ({ method: line.method, amount: digits(line.amount).toString() }));
}

/**
 * La monnaie se rend sur la part en espèces seulement : le client donne `given` pour
 * payer `cash` F en espèces. `null` s'il n'y a rien à rendre.
 */
export function cashChange(lines: readonly SplitLine[], given: string): bigint | null {
  const cash = lines.find((line) => line.method === "cash");
  if (!cash) return null;
  const owed = digits(cash.amount);
  const handed = digits(given);
  return handed > owed && owed > 0n ? handed - owed : null;
}
