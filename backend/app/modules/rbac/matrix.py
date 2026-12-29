"""Matrice des rôles système (ADR 0007).

Ces trois rôles sont créés dans chaque entreprise à sa création. Ils sont marqués
`is_system = true` : ni renommables, ni supprimables.

Le gérant reçoit **toutes** les permissions du catalogue. Les deux autres reçoivent
la liste ci-dessous, et rien d'autre.

Arbitrages consignés dans l'ADR :

* le vendeur **confirme** une vente et encaisse — c'est la caisse — mais n'annule
  jamais : une annulation touche à la fois le stock, la finance et la dette. Il
  encaisse **par la confirmation** (`sales:confirm`) : `payments:create`, la saisie
  d'un paiement à la main, n'est pas à lui (ADR 0103) ;
* l'ajustement manuel de stock (`inventory:update`) est réservé au gérant : c'est la
  seule écriture de stock qui ne vient pas d'un flux métier ;
* le comptable ne confirme aucune vente et ne touche pas au stock ;
* utilisateurs, rôles et paramètres d'entreprise : gérant uniquement ;
* le fil d'alertes est **personnel** : chacun lit et marque le sien, donc les trois
  rôles portent `notifications:read` et `notifications:update`. En revanche
  `system:read` — la santé du chemin asynchrone — reste au gérant seul : ce n'est ni
  une information comptable, ni une information de caisse (ADR 0032) ;
* `costs:read` — le prix d'achat et le gain **par article** — est au gérant sans
  exception (ADR 0137) : dans aucune ligne de la grille, jamais à un rôle sur mesure, pas
  même à l'accès support. Les bénéfices globaux restent à `analytics:read`.
"""

from __future__ import annotations

from typing import Final

from app.core import support_access

MANAGER: Final = "gerant"
SALESPERSON: Final = "vendeur"
ACCOUNTANT: Final = "comptable"

#: Libellés affichés en français ; le nom technique reste stable.
SYSTEM_ROLE_LABELS: Final[dict[str, str]] = {
    MANAGER: "Gérant",
    SALESPERSON: "Vendeur",
    ACCOUNTANT: "Comptable",
}

SALESPERSON_PERMISSIONS: Final[frozenset[str]] = frozenset(
    {
        "categories:read",
        "products:read",
        "prices:read",
        "suppliers:read",
        "customers:read",
        "customers:create",
        "customers:update",
        "sales:read",
        "sales:create",
        "sales:update",
        "sales:confirm",
        "sale_returns:read",
        "sale_returns:create",
        "quotes:read",
        "quotes:create",
        "quotes:update",
        "quotes:convert",
        "deliveries:read",
        "deliveries:create",
        "deliveries:update",
        "inventory:read",
        "payments:read",
        "dashboard:read",
        "dashboard:trend",
        "notifications:read",
        "notifications:update",
    }
)

ACCOUNTANT_PERMISSIONS: Final[frozenset[str]] = frozenset(
    {
        "company:read",
        "categories:read",
        "products:read",
        "prices:read",
        "suppliers:read",
        "customers:read",
        "sales:read",
        "sales:export",
        "sale_returns:read",
        "quotes:read",
        "deliveries:read",
        "inventory:read",
        "payments:read",
        "payments:create",
        "payments:update",
        "payments:cancel",
        "expenses:read",
        "expenses:create",
        "expenses:update",
        "expenses:delete",
        "debts:read",
        "debts:create",
        "debts:update",
        "dashboard:read",
        "dashboard:cash",
        "dashboard:receivables",
        "dashboard:trend",
        "analytics:read",
        "analytics:export",
        "insights:read",
        "insights:update",
        "audit:read",
        "audit:export",
        "importexport:export",
        "notifications:read",
        "notifications:update",
    }
)

#: Quatrième rôle, celui de l'accès support encadré (ADR 0092). Défini dans le noyau,
#: qui le pose sur le contexte d'un jeton de support (`core/deps.py`, et le noyau ne
#: dépend d'aucun module), et repris ici pour que la matrice reste le registre complet.
#: Il n'existe **pas** en base : aucune entreprise ne le voit, personne ne le reçoit.
SUPPORT_READONLY: Final = support_access.ROLE
SUPPORT_READONLY_PERMISSIONS: Final[frozenset[str]] = support_access.PERMISSIONS

#: `None` signifie « toutes les permissions du catalogue ».
SYSTEM_ROLES: Final[dict[str, frozenset[str] | None]] = {
    MANAGER: None,
    SALESPERSON: SALESPERSON_PERMISSIONS,
    ACCOUNTANT: ACCOUNTANT_PERMISSIONS,
}


#: Grille « Qui peut faire quoi » (écran 24c, ADR 0075, regroupée par l'ADR 0099) : une
#: ligne = un geste du commerçant, cochée pour un rôle quand il porte **toutes** ses
#: permissions. Tout droit du catalogue, sauf `roles:` et `costs:read`, appartient à au moins
#: une ligne (test-registre) ; le vendeur et le comptable par défaut sont exactement une
#: somme de lignes. Les lignes partagent parfois un droit (`debts:create`, `debts:read`,
#: `payments:read`) : décocher l'une le garde tant qu'une autre **cochée** le demande, jamais
#: pour une ligne seulement « en partie » (ADR 0103). « Vendre » ne donne pas
#: `payments:create` : la caisse encaisse par la confirmation ; « Encaisser une dette »
#: le donne, borné à l'encaissement de dettes client (`finance.record_manual_payment`).
ABILITIES: Final[dict[str, tuple[str, frozenset[str]]]] = {
    "base": (
        "Recevoir ses alertes et voir l’accueil",
        frozenset({"notifications:read", "notifications:update", "dashboard:read"}),
    ),
    # Sur l'accueil (ADR 0146) : trois chiffres, et aucun écran. « Voir l'argent » et
    # « Encaisser une dette » les donnent aussi : la case reste cochée tant qu'une ligne
    # plus large l'est, la grille ne promet jamais de cacher ce que l'accueil montre.
    "home_cash": ("Voir la caisse du jour", frozenset({"dashboard:cash"})),
    "home_receivables": (
        "Voir le total des dettes clients",
        frozenset({"dashboard:receivables"}),
    ),
    "home_trend": (
        "Voir le graphique des ventes de la semaine",
        frozenset({"dashboard:trend"}),
    ),
    "see": (
        "Voir les articles, le stock, les ventes et les fiches",
        frozenset(
            {
                "products:read",
                "categories:read",
                "prices:read",
                "inventory:read",
                "suppliers:read",
                "customers:read",
                "sales:read",
                "sale_returns:read",
                "quotes:read",
                "deliveries:read",
            }
        ),
    ),
    "sell": (
        "Vendre et enregistrer des retours",
        frozenset(
            {
                "sales:create",
                "sales:update",
                "sales:confirm",
                "payments:read",
                "customers:create",
                "customers:update",
                "sale_returns:create",
            }
        ),
    ),
    "quotes": (
        "Faire des devis et les transformer en vente",
        frozenset({"quotes:create", "quotes:update", "quotes:convert"}),
    ),
    "deliveries": (
        "Faire les bons de livraison",
        frozenset({"deliveries:create", "deliveries:update"}),
    ),
    "cancel_sale": (
        "Annuler une vente, rembourser un retour, abandonner une dette",
        frozenset({"sales:cancel", "sale_returns:confirm", "debts:write_off"}),
    ),
    "change_prices": (
        "Gérer les articles et les prix (aussi par fichier)",
        frozenset(
            {
                "products:create",
                "products:update",
                "products:delete",
                "categories:create",
                "categories:update",
                "categories:delete",
                "prices:create",
                "importexport:create",
            }
        ),
    ),
    "stock": (
        "Corriger le stock et recevoir des livraisons",
        frozenset({"inventory:create", "inventory:update", "debts:create"}),
    ),
    # Le dépôt-réserve (ADR 0148) : au gérant d'office, qu'il peut donner.
    "transfer": (
        "Transférer entre la boutique et le dépôt",
        frozenset({"inventory:transfer"}),
    ),
    # Inventaire physique (ADR 0157) : compter ne change pas le stock, valider si.
    "count_stock": (
        "Compter un inventaire",
        frozenset({"inventory:count"}),
    ),
    "validate_count": (
        "Valider un inventaire (corrige le stock)",
        frozenset({"inventory:validate_count"}),
    ),
    "parties": (
        "Gérer les clients et les fournisseurs",
        frozenset(
            {
                "customers:create",
                "customers:update",
                "customers:delete",
                "suppliers:create",
                "suppliers:update",
                "suppliers:delete",
            }
        ),
    ),
    "see_money": (
        "Voir l’argent, les bénéfices et les conseils",
        frozenset(
            {
                "analytics:read",
                "expenses:read",
                "payments:read",
                "debts:read",
                "insights:read",
                "insights:update",
                "dashboard:cash",
                "dashboard:receivables",
            }
        ),
    ),
    "collect_debt": (
        "Encaisser une dette",
        frozenset({"debts:read", "payments:create", "dashboard:receivables"}),
    ),
    "manage_money": (
        "Gérer les dettes, les dépenses et les paiements",
        frozenset(
            {
                "debts:create",
                "debts:update",
                "expenses:create",
                "expenses:update",
                "expenses:delete",
                "payments:update",
                "payments:cancel",
            }
        ),
    ),
    "audit": (
        "Voir le journal d’activité et les réglages",
        frozenset({"audit:read", "company:read"}),
    ),
    "export": (
        "Exporter des fichiers",
        frozenset({"sales:export", "analytics:export", "audit:export", "importexport:export"}),
    ),
    "manage_people": (
        "Gérer les personnes",
        frozenset({"users:create", "users:read", "users:update", "users:delete"}),
    ),
    "shop_settings": (
        "Modifier les réglages et voir l’état du système",
        frozenset({"company:update", "system:read"}),
    ),
}

#: Intertitres de la grille : une ligne qui n'est pas ici n'en a pas. L'écran nomme le
#: groupe (« Sur l'accueil ») ; le serveur ne donne que sa clé.
ABILITY_GROUPS: Final[dict[str, str]] = {
    "home_cash": "home",
    "home_receivables": "home",
    "home_trend": "home",
}

#: Lignes que la grille montre sans permettre de les changer : l'accueil et les alertes
#: sont à tous, gérer les personnes et les réglages reste au gérant (ADR 0007, 0032).
LOCKED_ABILITIES: Final[frozenset[str]] = frozenset({"base", "manage_people", "shop_settings"})

#: Ordre des colonnes de la grille ; pas de rôle sur mesure à l'écran.
GRID_ROLES: Final[tuple[str, ...]] = (MANAGER, SALESPERSON, ACCOUNTANT)
