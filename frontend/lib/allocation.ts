import { compareDecimal, subtractDecimal } from "./decimal";

/**
 * **Préremplissage** d'un règlement réparti sur plusieurs dettes (ADR 0055) : le montant
 * saisi couvre les dettes dans l'ordre donné (la plus ancienne échéance d'abord), chacune
 * à hauteur de son solde. Ce n'est qu'une proposition modifiable : le serveur refuse une
 * affectation au-delà du solde (409) ou du versement (422), et c'est lui qui fait foi.
 */
export function splitAcrossDebts(
  amount: string,
  debts: readonly { id: string; balance: string }[],
): Record<string, string> {
  const result: Record<string, string> = {};
  let remaining = amount;
  for (const debt of debts) {
    if (compareDecimal(remaining, "0") !== 1) break;
    // Une dette sans solde (déjà réglée, ou négative par erreur) ne reçoit rien (ADR 0088).
    if (compareDecimal(debt.balance, "0") !== 1) continue;
    const takesAll = compareDecimal(remaining, debt.balance) !== -1;
    const share = takesAll ? debt.balance : remaining;
    result[debt.id] = share;
    remaining = subtractDecimal(remaining, share) ?? "0";
  }
  return result;
}

export type InvoiceToSettle = { id: string; balance: string };

export type SettlementError =
  "none_checked" | "empty" | "too_much" | "line_too_much" | "sum_mismatch";

export type SettlementPlan = {
  /** Somme des restes cochés : le montant proposé, et le plafond (pas de trop-perçu). */
  checkedTotal: bigint;
  /** Ce que reçoit chaque facture cochée, dans l'ordre affiché ; jamais une décochée. */
  shares: Record<string, bigint>;
  /** En mode « Ajuster » : la somme des montants tapés ligne par ligne. */
  adjustedTotal: bigint;
  ok: boolean;
  error: SettlementError | null;
  /** La première ligne ajustée au-delà de son reste. */
  badLine: string | null;
};

function digits(typed: string | undefined): bigint {
  return typed && /^\d+$/.test(typed) ? BigInt(typed) : 0n;
}

function whole(value: string): bigint {
  const integer = value.trim().split(".")[0]?.replace(/\D/g, "") ?? "";
  return integer ? BigInt(integer) : 0n;
}

/**
 * Règlement facture par facture (prompt 47, bloc S ; ADR 0140). Les factures arrivent dans
 * l'ordre affiché (les plus en retard d'abord). Sans ajustement, le montant tapé couvre
 * les factures COCHÉES dans cet ordre ; avec « Ajuster », chaque ligne cochée porte son
 * montant et leur somme doit faire le montant reçu. Le serveur reste l'autorité : il
 * refuse toute affectation au-delà d'un solde ou du versement.
 */
export function settlementPlan({
  invoices,
  checked,
  amount,
  adjusted,
}: {
  invoices: readonly InvoiceToSettle[];
  checked: readonly string[];
  amount: string;
  adjusted: Record<string, string> | null;
}): SettlementPlan {
  const picked = invoices.filter(
    (invoice) => checked.includes(invoice.id) && whole(invoice.balance) > 0n,
  );
  const checkedTotal = picked.reduce((sum, invoice) => sum + whole(invoice.balance), 0n);
  const received = digits(amount);
  const shares: Record<string, bigint> = {};
  const plan = (
    error: SettlementError | null,
    extra: Partial<SettlementPlan> = {},
  ): SettlementPlan => ({
    checkedTotal,
    shares,
    adjustedTotal: 0n,
    ok: error === null,
    error,
    badLine: null,
    ...extra,
  });

  if (picked.length === 0) return plan("none_checked");
  if (adjusted) {
    let adjustedTotal = 0n;
    for (const invoice of picked) {
      const share = digits(adjusted[invoice.id]);
      if (share > whole(invoice.balance)) {
        return plan("line_too_much", { badLine: invoice.id, adjustedTotal });
      }
      if (share > 0n) shares[invoice.id] = share;
      adjustedTotal += share;
    }
    if (received === 0n) return plan("empty", { adjustedTotal });
    if (received > checkedTotal) return plan("too_much", { adjustedTotal });
    if (adjustedTotal !== received) return plan("sum_mismatch", { adjustedTotal });
    return plan(null, { adjustedTotal });
  }
  if (received === 0n) return plan("empty");
  if (received > checkedTotal) return plan("too_much");
  let remaining = received;
  for (const invoice of picked) {
    if (remaining === 0n) break;
    const balance = whole(invoice.balance);
    const share = remaining < balance ? remaining : balance;
    shares[invoice.id] = share;
    remaining -= share;
  }
  return plan(null);
}
