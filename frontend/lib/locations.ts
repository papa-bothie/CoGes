/**
 * Le dépôt-réserve côté écran (prompt 49, F2, ADR 0148) : la boutique (`store`), d’où l’on vend, et
 * le dépôt (`reserve`), Business seulement. Le serveur tient les quantités et refuse ce que l'offre
 * ne permet pas ; ces fonctions ne font que les lire et préparer l'aperçu d'un transfert.
 */
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal, subtractDecimal, addDecimal } from "@/lib/decimal";
import { labels } from "@/lib/labels";
import { hasFeature } from "@/lib/offres";

export type Place = Schemas["LocationKind"];
type Location = Schemas["LocationRead"];
type LocationQty = Schemas["LocationQty"];

/** Quantité d'un lieu sur une ligne de stock, « 0 » s'il n'y en a jamais eu. */
export function placeQty(
  line: { locations?: readonly LocationQty[] } | null | undefined,
  kind: Place,
): string {
  return line?.locations?.find((place) => place.kind === kind)?.qty_on_hand ?? "0";
}

export interface ReserveState {
  store: Location | null;
  reserve: Location | null;
  /** Une Réserve active : les écrans montrent les deux lieux. */
  hasReserve: boolean;
  /** L'offre permet de ranger en réserve (Business ou Premium). */
  canUseReserve: boolean;
  /** Repassée sur Pro : la Réserve ne fait plus que se vider vers le Magasin. */
  emptyOnly: boolean;
  /** Articles encore en réserve d'une boutique repassée sur Pro (le bandeau). */
  leftInReserve: number;
}

/** Ce que les écrans doivent savoir des lieux d'une boutique et de son offre. */
export function reserveState(
  locations: readonly Location[] | undefined,
  features: readonly string[] | undefined,
): ReserveState {
  const store = locations?.find((place) => place.kind === "store") ?? null;
  const reserve = locations?.find((place) => place.kind === "reserve" && place.is_active) ?? null;
  const canUseReserve = hasFeature(features, "stock_locations");
  const hasReserve = reserve !== null;
  const emptyOnly = hasReserve && !canUseReserve;
  return {
    store,
    reserve,
    hasReserve,
    canUseReserve,
    emptyOnly,
    leftInReserve: emptyOnly ? (reserve?.product_count ?? 0) : 0,
  };
}

export interface TransferPreview {
  fromAfter: string;
  toAfter: string;
  /** Le départ n'en a pas assez : le serveur refuserait, la ligne le dit avant. */
  short: boolean;
}

/** « Réserve 30 → 25, Magasin 8 → 13 » : ce qu'un transfert laissera de chaque côté. */
export function transferPreview(fromQty: string, toQty: string, qty: string): TransferPreview {
  const fromAfter = subtractDecimal(fromQty, qty) ?? fromQty;
  return {
    fromAfter,
    toAfter: addDecimal(toQty, qty) ?? toQty,
    short: compareDecimal(fromAfter, "0") === -1,
  };
}

/** Le manque d'une ligne de vente, si la Réserve peut le couvrir (sinon `null`). */
export function missingFromReserve(
  wanted: string,
  inStore: string,
  inReserve: string,
): string | null {
  const missing = subtractDecimal(wanted, inStore);
  if (missing === null || compareDecimal(missing, "0") !== 1) return null;
  return compareDecimal(inReserve, missing) === -1 ? null : missing;
}

/** « En boutique » / « Au dépôt » : le lieu dit comme un endroit (amendement du 17 décembre). */
export function placeIn(place: Place): string {
  return place === "store" ? labels.depot.inStore : labels.depot.inReserve;
}

const LAST_PLACE_KEY = "coges:delivery-place";

/** Le dernier lieu choisi pour une livraison, proposé la fois suivante. */
export function lastDeliveryPlace(): Place | null {
  try {
    const value = window.localStorage.getItem(LAST_PLACE_KEY);
    return value === "store" || value === "reserve" ? value : null;
  } catch {
    return null;
  }
}

export function rememberDeliveryPlace(place: Place): void {
  try {
    window.localStorage.setItem(LAST_PLACE_KEY, place);
  } catch {
    // Stockage refusé (navigation privée) : on proposera le Magasin, rien de grave.
  }
}

/** Ce que l'écran Vendre propose quand le Magasin manque et que la Réserve couvre le manque. */
export interface ReserveOffer {
  productId: string;
  /** Combien sortir de la réserve : exactement le manque. */
  missing: string;
}

/**
 * Lit un refus `insufficient_stock` du serveur (ADR 0148) : `requested`, `available` (le
 * Magasin) et `in_reserve`. Rien à proposer sans Réserve, ou si elle ne couvre pas tout le
 * manque : on ne déplace jamais de stock pour une vente qui resterait bloquée.
 */
export function reserveOfferFrom(error: unknown): ReserveOffer | null {
  if (typeof error !== "object" || error === null) return null;
  const { code, details } = error as { code?: unknown; details?: Record<string, unknown> };
  if (code !== "insufficient_stock" || !details) return null;
  const { product_id, requested, available, in_reserve } = details;
  if (
    typeof product_id !== "string" ||
    typeof requested !== "string" ||
    typeof available !== "string" ||
    typeof in_reserve !== "string"
  ) {
    return null;
  }
  const storeLeft = compareDecimal(available, "0") === 1 ? available : "0";
  const missing = missingFromReserve(requested, storeLeft, in_reserve);
  return missing ? { productId: product_id, missing } : null;
}

const STOCK_TAB_KEY = "coges:stock-place";

/** L'onglet du Stock choisi la dernière fois (« Tout » à la première visite). */
export function lastStockTab(): Place | "all" | null {
  try {
    const value = window.localStorage.getItem(STOCK_TAB_KEY);
    return value === "all" || value === "store" || value === "reserve" ? value : null;
  } catch {
    return null;
  }
}

export function rememberStockTab(tab: Place | "all"): void {
  try {
    window.localStorage.setItem(STOCK_TAB_KEY, tab);
  } catch {
    // Stockage refusé : l'adresse de la page garde encore le choix.
  }
}

const PRO_CARD_KEY = "coges:depot-pro-card";
/** La carte « Vous avez un dépôt ? » masquée ne revient pas avant 30 jours. */
export const PRO_CARD_QUIET_DAYS = 30;

export function proCardHidden(now: Date = new Date()): boolean {
  try {
    const value = Number(window.localStorage.getItem(PRO_CARD_KEY));
    return value > 0 && now.getTime() - value < PRO_CARD_QUIET_DAYS * 86_400_000;
  } catch {
    return false;
  }
}

export function hideProCard(now: Date = new Date()): void {
  try {
    window.localStorage.setItem(PRO_CARD_KEY, String(now.getTime()));
  } catch {
    // Stockage refusé : la carte reviendra, sans gêner.
  }
}
