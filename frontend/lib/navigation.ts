import {
  CreditCard,
  House,
  Lightbulb,
  Package,
  Settings,
  ShoppingCart,
  Users,
  type LucideIcon,
} from "lucide-react";

import type { Rubrique } from "@/components/kit/rubrique";
import { labels } from "@/lib/labels";
import { hasFeature, type FeatureCode } from "@/lib/offres";
import { can, type PermissionRule } from "@/lib/permissions";

export type NavTarget = { href: string; permission: PermissionRule | null };

/**
 * Un écran de la rubrique, montré en rangée en tête de ses pages (« Ventes · Devis ·
 * Livraisons », ADR 0136). `feature` : droit d'offre ; sans lui, l'entrée reste visible avec
 * un cadenas et mène à l'invitation à passer à Business (jamais cachée, jamais un 403 brut).
 */
export type NavChild = {
  key: string;
  label: string;
  href: string;
  permission: PermissionRule;
  feature?: FeatureCode;
};

export type ResolvedNavChild = Omit<NavChild, "permission" | "feature"> & { locked: boolean };

export type NavItem = {
  label: string;
  icon: LucideIcon;
  /** Couleur de l'onglet actif (maquette v2). */
  rubrique: Rubrique;
  /** Préfixes de chemins qui allument l'entrée : une rubrique couvre plusieurs pages. */
  matches: readonly string[];
  /**
   * Les écrans de la rubrique, dans l'ordre de préférence, chacun avec **son** droit
   * (celui du registre `lib/access.ts`, vérifié par un test). L'entrée s'affiche si l'un
   * est permis et s'ouvre sur le premier permis : jamais un écran par un droit voisin
   * (ADR 0099).
   */
  targets: readonly NavTarget[];
  /** Les écrans de la rubrique montrés en rangée sous la barre (voir `NavChild`). */
  children?: readonly NavChild[];
};

/** Une entrée prête à afficher : l'écran où elle mène pour cette personne. */
export type ResolvedNavItem = Omit<NavItem, "targets" | "children"> & { href: string };

/**
 * Les cinq entrées de la maquette v2 (écran 01), dans son ordre, plus « Conseils » à droite.
 *
 * Chaque entrée suit le droit exact de ses écrans (ADR 0099) : le vendeur, qui lit le
 * stock, voit Stock en lecture ; un comptable à qui le gérant n'a laissé que « Encaisser
 * une dette » voit Argent ouvert sur les dettes, pas sur les comptes qu'il ne lit plus.
 */
export const MAIN_NAV: readonly NavItem[] = [
  {
    label: labels.kit.nav.home,
    icon: House,
    rubrique: "ventes",
    matches: ["/dashboard"],
    targets: [{ href: "/dashboard", permission: "dashboard:read" }],
  },
  {
    label: labels.kit.nav.sell,
    icon: ShoppingCart,
    rubrique: "ventes",
    matches: ["/sales"],
    targets: [
      { href: "/sales/new", permission: "sales:create" },
      { href: "/sales", permission: "sales:read" },
      { href: "/sales/quotes", permission: "quotes:read" },
      { href: "/sales/deliveries", permission: "deliveries:read" },
    ],
    children: [
      { key: "sales", label: labels.quotes.tabs.sales, href: "/sales", permission: "sales:read" },
      {
        key: "quotes",
        label: labels.quotes.tabs.quotes,
        href: "/sales/quotes",
        permission: "quotes:read",
        feature: "quotes",
      },
      {
        key: "deliveries",
        label: labels.quotes.tabs.deliveries,
        href: "/sales/deliveries",
        permission: "deliveries:read",
      },
    ],
  },
  {
    label: labels.kit.nav.stock,
    icon: Package,
    rubrique: "stock",
    matches: ["/products", "/inventory"],
    targets: [{ href: "/products", permission: "inventory:read" }],
  },
  {
    label: labels.kit.nav.clients,
    icon: Users,
    rubrique: "clients",
    matches: ["/customers", "/suppliers"],
    targets: [
      { href: "/customers", permission: "customers:read" },
      { href: "/suppliers", permission: "suppliers:read" },
    ],
  },
  {
    label: labels.kit.nav.money,
    icon: CreditCard,
    rubrique: "argent",
    matches: ["/finance"],
    targets: [
      { href: "/finance", permission: "analytics:read" },
      { href: "/finance/debts", permission: "debts:read" },
      { href: "/finance/expenses", permission: "expenses:read" },
    ],
  },
];

export const ADVICE_NAV: NavItem = {
  label: labels.kit.nav.advice,
  icon: Lightbulb,
  rubrique: "conseils",
  matches: ["/insights", "/analytics"],
  targets: [{ href: "/insights", permission: "insights:read" }],
};

/** Les réglages, derrière l'engrenage : chaque page a son droit. */
export const SETTINGS_NAV: readonly NavItem[] = [
  {
    label: labels.shell.settings,
    icon: Settings,
    rubrique: "ventes",
    matches: ["/settings"],
    targets: [
      { href: "/settings", permission: "company:read" },
      { href: "/settings/people", permission: "users:read" },
      { href: "/settings/rights", permission: "roles:read" },
      { href: "/settings/history", permission: "audit:read" },
      {
        href: "/settings/files",
        permission: {
          anyOf: ["importexport:export", "importexport:create", "sales:export", "analytics:export"],
        },
      },
    ],
  },
];

/** L'entrée telle que cette personne la voit, ou `null` si aucun de ses écrans n'est permis. */
export function resolveNav(
  item: NavItem,
  permissions: readonly string[] | undefined,
): ResolvedNavItem | null {
  const target = item.targets.find(
    (candidate) => candidate.permission === null || can(permissions, candidate.permission),
  );
  if (!target) return null;
  return {
    label: item.label,
    icon: item.icon,
    rubrique: item.rubrique,
    matches: item.matches,
    href: target.href,
  };
}

export function visibleNav(
  items: readonly NavItem[],
  permissions: readonly string[] | undefined,
): ResolvedNavItem[] {
  return items.flatMap((item) => resolveNav(item, permissions) ?? []);
}

/** La rubrique Vendre : ses sous-entrées font la rangée « Ventes · Devis · Livraisons ». */
export const SELL_NAV: NavItem = MAIN_NAV[1]!;

/**
 * Les sous-entrées permises à cette personne. Le cadenas ne se pose qu'une fois l'offre
 * connue (`features` défini) : une entrée réservée reste visible sur Pro.
 */
export function visibleChildren(
  item: NavItem,
  permissions: readonly string[] | undefined,
  features: readonly string[] | undefined,
): ResolvedNavChild[] {
  return (item.children ?? []).flatMap((child) =>
    can(permissions, child.permission)
      ? [
          {
            key: child.key,
            label: child.label,
            href: child.href,
            locked:
              child.feature !== undefined &&
              features !== undefined &&
              !hasFeature(features, child.feature),
          },
        ]
      : [],
  );
}

export function isActive(pathname: string, item: Pick<NavItem, "matches">): boolean {
  return item.matches.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}
