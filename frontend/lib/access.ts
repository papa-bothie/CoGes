import type { PermissionRule } from "@/lib/permissions";

/**
 * Registre des écrans (prompt 28, C3, ADR 0099) : pour chaque page de `app/(app)`, le droit
 * exact que son écran exige, celui de la route de l'API qu'il lit ou écrit d'abord. Les
 * entrées du menu, les tuiles du tableau de bord et la garde de page s'y rapportent ; un
 * test échoue si une page n'y figure pas. Le serveur reste l'autorité : ce registre ne
 * fait que refléter ses refus, sans charger de données pour rien.
 *
 * `null` : écran ouvert à toute personne connectée (son compte, ses alertes).
 */
export const ROUTE_ACCESS: Readonly<Record<string, PermissionRule | null>> = {
  "/dashboard": "dashboard:read",
  "/notifications": "notifications:read",
  // « Changer mon mot de passe » (ADR 0098) : à toute personne, depuis le menu du compte.
  "/account/password": null,
  // Notifications sur le téléphone (ADR 0120) : ses propres alertes, donc le droit de les lire.
  "/account/notifications": "notifications:read",

  "/sales": "sales:read",
  "/sales/new": "sales:create",
  "/sales/[id]": "sales:read",
  "/sales/[id]/edit": "sales:update",
  "/sales/[id]/receipt": "sales:read",
  "/sales/[id]/returns/new": "sale_returns:create",
  "/sales/returns/[id]": "sale_returns:read",
  "/sales/returns/[id]/receipt": "sale_returns:read",
  // Devis (ADR 0136) : l'offre est vérifiée par le serveur, l'écran montre la carte Business.
  "/sales/quotes": "quotes:read",
  "/sales/quotes/new": "quotes:create",
  "/sales/quotes/[id]": "quotes:read",
  "/sales/quotes/[id]/edit": "quotes:update",
  // Bons de livraison (ADR 0136) : toutes les offres.
  "/sales/deliveries": "deliveries:read",
  "/sales/deliveries/[id]": "deliveries:read",

  "/products": "inventory:read",
  "/products/new": { allOf: ["products:create", "inventory:create"] },
  "/products/categories": "categories:read",
  "/products/[id]": "products:read",
  "/products/[id]/edit": "products:update",
  "/products/[id]/etiquette": "products:read",
  "/inventory": "inventory:read",
  "/inventory/adjust": "inventory:create",
  // « À compléter » (ADR 0138) : la liste nomme des prix d'achat, au gérant seul.
  "/inventory/a-completer": { allOf: ["costs:read", "inventory:read"] },
  "/inventory/receive": { allOf: ["inventory:create", "debts:create"] },
  "/inventory/transfer": "inventory:transfer",
  // Inventaire physique (ADR 0157) : l'historique se lit avec le stock, sur toute offre.
  "/inventory/counts": "inventory:read",
  "/inventory/counts/new": "inventory:count",
  "/inventory/counts/[id]": "inventory:read",
  // La page Dépôt (prompt 49, point 7) : la liste du dépôt, lue comme le Stock.
  "/inventory/depot": "inventory:read",

  "/customers": "customers:read",
  "/customers/new": "customers:create",
  "/customers/[id]": "customers:read",
  "/customers/[id]/edit": "customers:update",
  "/customers/[id]/statement": "debts:read",
  "/suppliers": "suppliers:read",
  "/suppliers/new": "suppliers:create",
  "/suppliers/[id]": "suppliers:read",
  "/suppliers/[id]/edit": "suppliers:update",
  "/suppliers/[id]/statement": "debts:read",

  "/finance": "analytics:read",
  "/finance/cash": "analytics:read",
  "/finance/collect": { allOf: ["debts:read", "payments:create"] },
  // Payer un fournisseur sort de l'argent : « Gérer… les paiements » (ADR 0103).
  "/finance/pay": { allOf: ["debts:read", "payments:create", "payments:update"] },
  "/finance/debts": "debts:read",
  "/finance/receipts/[id]": "payments:read",
  "/finance/payments/[id]": "payments:read",
  "/finance/expenses": "expenses:read",
  "/finance/expenses/all": "expenses:read",

  "/insights": "insights:read",
  "/analytics": "insights:read",

  "/settings": "company:read",
  "/settings/people": "users:read",
  "/settings/rights": "roles:read",
  "/settings/history": "audit:read",
  // Un seul écran pour les deux gestes : exporter, et importer des articles (ADR 0099).
  // Les PDF du comptable y arrivent aussi (ADR 0114) : leurs droits d'export l'ouvrent.
  "/settings/files": {
    anyOf: ["importexport:export", "importexport:create", "sales:export", "analytics:export"],
  },
  // « Mon abonnement » (ADR 0132) : le droit de `GET /subscription`, réservé au gérant.
  "/settings/subscription": "company:update",
};

/**
 * Exports PDF pour le comptable (prompt 35, bloc X, ADR 0114) : le droit de lecture de
 * l'écran **et** un droit d'export existant, les mêmes que `PDF_RIGHTS` côté serveur.
 */
export const PDF_EXPORTS = {
  sales: { allOf: ["sales:read", "sales:export"] },
  cash: { allOf: ["analytics:read", "analytics:export"] },
  stock: { allOf: ["inventory:read", "analytics:export"] },
  expenses: { allOf: ["expenses:read", "analytics:export"] },
  debts: { allOf: ["debts:read", "analytics:export"] },
  purchases: { allOf: ["debts:read", "analytics:export"] },
} as const satisfies Record<string, PermissionRule>;

/** L'historique des transferts exporté (ADR 0149) : les droits de l'état du stock. */
export const TRANSFER_EXPORTS = PDF_EXPORTS.stock;

const PATTERNS = Object.keys(ROUTE_ACCESS).map((pattern) => ({
  pattern,
  segments: pattern.split("/").filter(Boolean),
}));

/** Le motif du registre qui décrit ce chemin (`/sales/abc` → `/sales/[id]`), s'il existe. */
export function routePattern(pathname: string): string | undefined {
  const parts = pathname.split("?")[0]!.split("/").filter(Boolean);
  let best: { pattern: string; dynamic: number } | undefined;
  for (const { pattern, segments } of PATTERNS) {
    if (segments.length !== parts.length) continue;
    let dynamic = 0;
    const fits = segments.every((segment, index) => {
      if (segment.startsWith("[")) {
        dynamic += 1;
        return true;
      }
      return segment === parts[index];
    });
    // Un segment écrit en toutes lettres l'emporte sur un paramètre (`/sales/new`).
    if (fits && (!best || dynamic < best.dynamic)) best = { pattern, dynamic };
  }
  return best?.pattern;
}

/**
 * Le droit qu'exige ce chemin : `undefined` si le chemin n'est pas au registre (aucune
 * garde, le serveur tranche), `null` s'il est ouvert à tous.
 */
export function routeRule(pathname: string): PermissionRule | null | undefined {
  const pattern = routePattern(pathname);
  return pattern === undefined ? undefined : ROUTE_ACCESS[pattern];
}
