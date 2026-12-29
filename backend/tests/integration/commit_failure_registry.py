"""Registre des écritures face à un COMMIT refusé (lot C, C1 ; ADR 0086).

Chaque route POST/PUT/PATCH/DELETE de l'API y est classée :

* `Critical` — écriture testée par `test_commit_failure_all_writes.py` : son scénario
  prépare l'état nécessaire (par l'API, transactions validées) puis décrit l'appel ;
* `Exempt` — avec la raison écrite.

Une route ajoutée plus tard et absente d'ici fait échouer la CI.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from app.core.tenancy import TenantContext, tenant_transaction
from app.modules.notifications.repository import NotificationRepository
from tests.conftest import DemoCompany, auth_headers, role_id, write_headers

#: Écritures qui exigent `Idempotency-Key` (ADR 0027) : la clé y est enregistrée avec
#: la réponse, donc un rejeu identique doit rendre la même réponse sans réécrire.
KEYED = frozenset(
    {
        "/api/v1/payments",
        "/api/v1/settlements",
        "/api/v1/payments/{payment_id}/cancel",
        "/api/v1/debts",
        "/api/v1/expenses",
        "/api/v1/sales/{sale_id}/confirm",
        "/api/v1/sales/{sale_id}/correct",
        "/api/v1/sales/{sale_id}/returns",
        "/api/v1/sale-returns/{return_id}/refunds",
        "/api/v1/imports/{kind}",
        "/api/v1/inventory/deliveries",
        "/api/v1/inventory/transfers",
        "/api/v1/exports/pdf",
        "/api/v1/stock-counts/{count_id}/validate",
    }
)


@dataclass(frozen=True, slots=True)
class Call:
    method: str
    path: str
    json: Any = None
    files: dict[str, Any] | None = None
    params: dict[str, str] | None = None


@dataclass
class World:
    """Fabrique les objets dont un scénario a besoin, par l'API, comme un client."""

    client: TestClient
    token: str
    company: DemoCompany
    session_factory: sessionmaker[Any]
    analytics_factory: sessionmaker[Any]
    cache: dict[str, str] = field(default_factory=dict)

    # -- appels ------------------------------------------------------------------
    def post(self, path: str, json: Any = None) -> dict[str, Any]:
        response = self.client.post(path, headers=write_headers(self.token), json=json)
        assert response.status_code in (200, 201), f"{path} : {response.text}"
        return dict(response.json())

    def get(self, path: str) -> dict[str, Any]:
        response = self.client.get(path, headers=auth_headers(self.token))
        assert response.status_code == 200, f"{path} : {response.text}"
        return dict(response.json())

    def deleted(self, kind: str, entity_id: str) -> str:
        """Une fiche supprimée à l'instant, à remettre par « Annuler » (ADR 0150)."""
        path = f"/api/v1/{kind}/{entity_id}"
        response = self.client.delete(path, headers=auth_headers(self.token))
        assert response.status_code == 200, f"{path} : {response.text}"
        return entity_id

    @staticmethod
    def marker() -> str:
        return uuid4().hex[:8]

    # -- référentiels --------------------------------------------------------------
    def product(self, stock: str = "20") -> str:
        m = self.marker()
        product = self.post(
            "/api/v1/products",
            {"sku": f"C1-{m}", "name": f"Article C1 {m}", "unit_price": "1000.00"},
        )
        if stock == "0":
            # Un article qui a du stock ne se supprime pas (CG004, ADR 0088).
            return str(product["id"])
        self.post(
            "/api/v1/inventory/movements",
            {
                "product_id": product["id"],
                "type": "initial",
                "qty_delta": stock,
                "unit_cost": "600",
            },
        )
        return str(product["id"])

    def customer(self) -> str:
        return str(self.post("/api/v1/customers", {"name": f"Client C1 {self.marker()}"})["id"])

    def supplier(self) -> str:
        return str(
            self.post("/api/v1/suppliers", {"name": f"Fournisseur C1 {self.marker()}"})["id"]
        )

    def category(self) -> str:
        return str(self.post("/api/v1/categories", {"name": f"Rayon C1 {self.marker()}"})["id"])

    def expense_category(self) -> str:
        return str(
            self.post(
                "/api/v1/expense-categories",
                {"name": f"Charge C1 {self.marker()}", "kind": "variable"},
            )["id"]
        )

    def expense(self) -> str:
        return str(
            self.post(
                "/api/v1/expenses",
                {
                    "category_id": self.expense_category(),
                    "label": "Dépense C1",
                    "amount": "2500",
                    "spent_at": date.today().isoformat(),
                },
            )["id"]
        )

    def role(self) -> str:
        return str(self.post("/api/v1/roles", {"name": f"Rôle C1 {self.marker()}"})["id"])

    def user(self) -> str:
        m = self.marker()
        return str(
            self.post(
                "/api/v1/users",
                {
                    "email": f"c1-{m}@example.com",
                    "full_name": f"Personne C1 {m}",
                    "password": "mot-de-passe-de-test-01",
                    "role_ids": [role_id(self.client, self.token, "vendeur")],
                },
            )["id"]
        )

    # -- ventes et argent ------------------------------------------------------------
    def draft_sale(self, *, customer: str | None = None) -> tuple[str, str]:
        sale = self.post("/api/v1/sales", {"customer_id": customer} if customer else {})
        item = self.post(
            f"/api/v1/sales/{sale['id']}/items", {"product_id": self.product(), "qty": "2"}
        )
        return str(sale["id"]), str(item["id"])

    def confirmed_sale(self) -> tuple[str, str, dict[str, Any]]:
        sale_id, item_id = self.draft_sale()
        total = self.get(f"/api/v1/sales/{sale_id}")["total"]
        confirmed = self.post(
            f"/api/v1/sales/{sale_id}/confirm", {"paid_amount": total, "method": "cash"}
        )
        return sale_id, item_id, confirmed

    def credit_sale(self) -> str:
        """Vente confirmée à crédit, sans encaissement : la seule qui s'annule."""
        sale_id, _ = self.draft_sale(customer=self.customer())
        self.post(f"/api/v1/sales/{sale_id}/confirm", {"paid_amount": "0", "method": "cash"})
        return sale_id

    def customer_debt(self) -> tuple[str, str]:
        customer = self.customer()
        sale_id, _ = self.draft_sale(customer=customer)
        self.post(f"/api/v1/sales/{sale_id}/confirm", {"paid_amount": "0", "method": "cash"})
        debts = self.get(f"/api/v1/debts?customer_id={customer}")["items"]
        return customer, str(debts[0]["id"])

    def payment(self) -> str:
        _, debt = self.customer_debt()
        return str(
            self.post(
                "/api/v1/payments",
                {
                    "direction": "inflow",
                    "method": "cash",
                    "amount": "500",
                    "allocations": [{"debt_id": debt, "amount": "500"}],
                },
            )["id"]
        )

    def quote(self, *, status: str | None = None) -> str:
        """Un devis d'une ligne (ADR 0136), passé au statut demandé."""
        quote_id = str(
            self.post(
                "/api/v1/quotes",
                {
                    "customer_name": f"Prospect C1 {self.marker()}",
                    "lines": [{"product_id": self.product(), "qty": "1"}],
                },
            )["id"]
        )
        if status is not None:
            self.post(f"/api/v1/quotes/{quote_id}/status", {"status": status})
        return quote_id

    def stock_count(self, *, counted: str | None = None) -> tuple[str, str]:
        """Un inventaire ouvert (celui d'avant abandonné) et un de ses articles (ADR 0157)."""
        for item in self.get("/api/v1/stock-counts")["items"]:
            if item["status"] == "open":
                self.post(f"/api/v1/stock-counts/{item['id']}/abandon")
        product = self.product()
        count = str(self.post("/api/v1/stock-counts", {})["id"])
        if counted is not None:
            self.post(
                f"/api/v1/stock-counts/{count}/entries", {"product_id": product, "qty": counted}
            )
        return count, product

    def delivery_note(self) -> str:
        """Le bon d'une vente confirmée (ADR 0136)."""
        return str(self.post("/api/v1/delivery-notes", {"sale_id": self.confirmed_sale()[0]})["id"])

    def sale_return(self) -> str:
        sale_id, item_id, _ = self.confirmed_sale()
        return str(
            self.post(
                f"/api/v1/sales/{sale_id}/returns",
                {"lines": [{"sale_item_id": item_id, "qty": "1"}]},
            )["id"]
        )

    def movement(self) -> str:
        product = self.product()
        return str(
            self.post(
                "/api/v1/inventory/movements",
                {"product_id": product, "qty_delta": "-1", "reason_code": "damaged"},
            )["id"]
        )

    # -- dépôt-réserve (ADR 0148) -----------------------------------------------------
    def location(self, kind: str) -> str:
        places = self.get("/api/v1/inventory/locations")["items"]
        return str(next(place["id"] for place in places if place["kind"] == kind))

    def reserve(self) -> str:
        return str(self.post("/api/v1/inventory/locations/reserve")["id"])

    def close_reserve(self) -> None:
        """Ferme la Réserve active, vide (aucune route ne le fait encore) : l'activation
        écrit alors à nouveau. Le trigger refuse une Réserve garnie (`CG071`)."""
        ctx = TenantContext(user_id=self.company.manager_id, company_id=self.company.company_id)
        with tenant_transaction(ctx, session_factory=self.session_factory) as session:
            session.execute(
                text(
                    "UPDATE stock_locations SET is_active = false "
                    "WHERE kind = 'reserve' AND is_active"
                )
            )

    # -- semés hors API (aucune route ne les crée) ---------------------------------------
    def notification(self) -> str:
        ctx = TenantContext(user_id=self.company.manager_id, company_id=self.company.company_id)
        with tenant_transaction(ctx, session_factory=self.session_factory) as session:
            row = NotificationRepository(ctx=ctx, session=session).add_for_user(
                user_id=self.company.manager_id,
                notification_type="stock_low",
                title="Stock bas — C1",
                body=None,
                data={},
            )
            session.flush()
            return str(row.id)

    def insight(self) -> str:
        ctx = TenantContext.bootstrap(self.company.company_id)
        with tenant_transaction(ctx, session_factory=self.analytics_factory) as session:
            return str(
                session.execute(
                    text(
                        "INSERT INTO insights (company_id, insight_type, severity, title, "
                        "dedupe_key) VALUES (:c, 'slow_mover', 'info', 'Écoulement lent — C1', "
                        ":k) RETURNING id"
                    ),
                    {"c": self.company.company_id, "k": f"c1-{self.marker()}"},
                ).scalar_one()
            )


Scenario = Callable[[World], Call]


@dataclass(frozen=True, slots=True)
class Critical:
    scenario: Scenario


@dataclass(frozen=True, slots=True)
class Exempt:
    reason: str


def _delivery(w: World) -> Call:
    return Call(
        "POST",
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": w.supplier(),
            "lines": [{"product_id": w.product(), "qty": "5", "unit_cost": "650"}],
            "payment_mode": "now",
            "method": "cash",
        },
    )


def _activate_reserve(w: World) -> Call:
    w.close_reserve()
    return Call("POST", "/api/v1/inventory/locations/reserve")


def _open_count(w: World) -> Call:
    count, _ = w.stock_count()
    w.post(f"/api/v1/stock-counts/{count}/abandon")
    return Call("POST", "/api/v1/stock-counts", {})


def _count_entry(w: World) -> Call:
    count, product = w.stock_count()
    return Call(
        "POST", f"/api/v1/stock-counts/{count}/entries", {"product_id": product, "qty": "18"}
    )


def _count_import(w: World) -> Call:
    count, product = w.stock_count()
    [line] = w.get(f"/api/v1/stock-counts/{count}/lines?product_id={product}")["items"]
    sheet = f"Identifiant;Compté\n{line['id']};16\n".encode()
    return Call(
        "POST",
        f"/api/v1/stock-counts/{count}/import",
        files={"file": ("feuille.csv", sheet, "text/csv")},
    )


def _transfer(w: World) -> Call:
    """Tout le contenu de la Réserve vers le Magasin : elle reste vide, et se referme."""
    reserve = w.reserve()
    product = w.product(stock="0")
    w.post(
        "/api/v1/inventory/deliveries",
        {
            "supplier_id": w.supplier(),
            "lines": [{"product_id": product, "qty": "5", "unit_cost": "650"}],
            "payment_mode": "now",
            "method": "cash",
            "location_id": reserve,
        },
    )
    return Call(
        "POST",
        "/api/v1/inventory/transfers",
        {
            "from_location_id": reserve,
            "to_location_id": w.location("store"),
            "lines": [{"product_id": product, "qty": "5"}],
        },
    )


def _new_product_with_stock(w: World) -> Call:
    m = w.marker()
    return Call(
        "POST",
        "/api/v1/inventory/products",
        {
            "name": f"Nouvel article C1 {m}",
            "unit_price": "1200",
            "opening_qty": "4",
            "cost_price": "700",
        },
    )


def _purchase_cost(w: World) -> Call:
    """Un article reçu sans prix d'achat, que le gérant renseigne (ADR 0138)."""
    product = w.post(
        "/api/v1/inventory/products",
        {"name": f"Sans prix C1 {w.marker()}", "unit_price": "900", "opening_qty": "3"},
    )["product"]["id"]
    return Call(
        "POST", f"/api/v1/inventory/products/{product}/purchase-cost", {"cost_price": "450"}
    )


def _import_customers(w: World) -> Call:
    content = f"Nom;Téléphone\nImporté C1 {w.marker()};77 000 00 01\n".encode()
    return Call(
        "POST",
        "/api/v1/imports/customers",
        files={"file": ("import.csv", content, "application/octet-stream")},
    )


def _logo_png(w: World) -> bytes:
    """Un PNG différent à chaque appel : le logo change vraiment."""
    import io

    from PIL import Image

    shade = int(w.marker()[:2], 16)
    buffer = io.BytesIO()
    Image.new("RGB", (32, 16), (shade, 80, 40)).save(buffer, format="PNG")
    return buffer.getvalue()


def _put_logo(w: World) -> Call:
    return Call(
        "PUT",
        "/api/v1/companies/me/logo",
        files={"file": ("logo.png", _logo_png(w), "image/png")},
    )


def _delete_logo(w: World) -> Call:
    prepared = w.client.put(
        "/api/v1/companies/me/logo",
        headers=auth_headers(w.token),
        files={"file": ("logo.png", _logo_png(w), "image/png")},
    )
    assert prepared.status_code == 200, prepared.text
    return Call("DELETE", "/api/v1/companies/me/logo")


def _payment(w: World) -> Call:
    _, debt = w.customer_debt()
    return Call(
        "POST",
        "/api/v1/payments",
        {
            "direction": "inflow",
            "method": "wave",
            "amount": "700",
            "allocations": [{"debt_id": debt, "amount": "700"}],
        },
    )


def _settlement(w: World) -> Call:
    _, debt = w.customer_debt()
    return Call(
        "POST",
        "/api/v1/settlements",
        {
            "direction": "inflow",
            "parts": [{"method": "cash", "amount": "300"}, {"method": "wave", "amount": "400"}],
            "allocations": [{"debt_id": debt, "amount": "700"}],
        },
    )


def _confirm(w: World) -> Call:
    sale_id, _ = w.draft_sale()
    total = w.get(f"/api/v1/sales/{sale_id}")["total"]
    return Call(
        "POST", f"/api/v1/sales/{sale_id}/confirm", {"paid_amount": total, "method": "cash"}
    )


def _sale_return(w: World) -> Call:
    sale_id, item_id, _ = w.confirmed_sale()
    return Call(
        "POST",
        f"/api/v1/sales/{sale_id}/returns",
        {"lines": [{"sale_item_id": item_id, "qty": "1"}]},
    )


def _refund(w: World) -> Call:
    return Call(
        "POST",
        f"/api/v1/sale-returns/{w.sale_return()}/refunds",
        {"amount": "500", "method": "cash"},
    )


def _item(w: World) -> tuple[str, str]:
    return w.draft_sale()


def _restore_items(w: World) -> Call:
    """« Annuler » (ADR 0150) : un panier vidé, puis ses lignes remises."""
    sale_id, _ = w.draft_sale()
    cleared = w.client.delete(f"/api/v1/sales/{sale_id}/items", headers=write_headers(w.token))
    assert cleared.status_code == 200, cleared.text
    lines = [
        {
            key: line[key]
            for key in ("product_id", "qty", "unit_price", "price_reason", "discount", "created_at")
        }
        for line in cleared.json()["items"]
    ]
    return Call("POST", f"/api/v1/sales/{sale_id}/items/restore", {"items": lines})


REGISTRY: dict[tuple[str, str], Critical | Exempt] = {
    # --- Authentification : pas de transaction d'entreprise ouverte par le client.
    ("POST", "/api/v1/auth/login"): Exempt(
        "transaction d'identité puis de session, testée par test_login_throttle et "
        "test_temporary_password_expiry (aucune écriture métier)"
    ),
    ("POST", "/api/v1/auth/refresh"): Exempt(
        "rotation de session, couverte par test_auth (réutilisation, délai de grâce)"
    ),
    ("POST", "/api/v1/auth/logout"): Exempt("révocation de session, idempotente par nature"),
    # Web Push (ADR 0120) : un abonnement d'appareil n'est pas une donnée de gestion ; le
    # navigateur le renvoie à chaque ouverture de l'écran, l'arrêt est idempotent.
    # Photo d'un article (ADR 0121) : exige un compte Cloudinary, absent de cette suite.
    # L'échec au COMMIT est prouvé à part, avec un faux Cloudinary
    # (`test_product_photos.py::test_a_refused_commit_neither_changes_the_article_nor_…`).
    ("PUT", "/api/v1/products/{product_id}/photo"): Exempt(
        "dépôt chez Cloudinary ; COMMIT refusé prouvé par test_product_photos.py"
    ),
    ("DELETE", "/api/v1/products/{product_id}/photo"): Exempt(
        "exige une photo déposée ; COMMIT refusé prouvé par test_product_photos.py"
    ),
    ("POST", "/api/v1/notifications/push/subscriptions"): Exempt(
        "abonnement d'un appareil, renvoyé par le navigateur, sans donnée de gestion"
    ),
    ("POST", "/api/v1/notifications/push/subscriptions/remove"): Exempt(
        "arrêt d'un abonnement, idempotent, sans donnée de gestion"
    ),
    # --- Administration de la plateforme (ADR 0089) : aucune entreprise ne s'y connecte,
    # le harnais ci-dessous parle en commerçant. Leur COMMIT refusé est prouvé à part.
    ("POST", "/api/v1/platform/auth/login"): Exempt(
        "connexion de l'administration, sous coges_app_platform : test_platform_admin"
    ),
    ("POST", "/api/v1/platform/auth/refresh"): Exempt(
        "rotation de session de l'administration, couverte par test_platform_admin"
    ),
    ("POST", "/api/v1/platform/auth/logout"): Exempt(
        "révocation de session de l'administration, idempotente par nature"
    ),
    ("PATCH", "/api/v1/platform/companies/{company_id}/status"): Exempt(
        "COMMIT refusé prouvé par test_platform_admin::test_a_refused_commit_keeps_the_status "
        "(statut inchangé, aucun e-mail)"
    ),
    # Abonnements (ADR 0091) : même harnais que le statut, sur l'offre et sur le paiement.
    ("PATCH", "/api/v1/platform/companies/{company_id}/subscription"): Exempt(
        "COMMIT refusé prouvé par test_subscriptions_api::test_a_refused_commit_records_nothing "
        "(offre et statut inchangés, aucun e-mail)"
    ),
    ("POST", "/api/v1/platform/companies/{company_id}/payments"): Exempt(
        "COMMIT refusé prouvé par test_subscriptions_api::test_a_refused_commit_records_nothing "
        "(aucun paiement, période inchangée)"
    ),
    # Droits acquis (ADR 0132) : même harnais.
    ("PUT", "/api/v1/platform/companies/{company_id}/subscription/acquired-rights"): Exempt(
        "COMMIT refusé prouvé par test_subscriptions_api::test_a_refused_commit_records_nothing "
        "(droits et plafond acquis inchangés)"
    ),
    # « Prolonger » (ADR 0133) : même harnais.
    ("POST", "/api/v1/platform/companies/{company_id}/subscription/extend"): Exempt(
        "COMMIT refusé prouvé par test_subscriptions_api::test_a_refused_commit_records_nothing "
        "(fin d'essai inchangée)"
    ),
    # Accès support (ADR 0092) : l'ouverture et la fermeture écrivent aussi le journal de
    # l'entreprise, validé avant celui de l'administration ; un COMMIT refusé de ce
    # dernier ne rend aucun jeton.
    ("POST", "/api/v1/platform/companies/{company_id}/support-sessions"): Exempt(
        "COMMIT refusé prouvé par test_support_access::test_a_refused_commit_gives_no_token "
        "(aucune session, aucun jeton)"
    ),
    ("POST", "/api/v1/platform/support-sessions/{session_id}/token"): Exempt(
        "COMMIT refusé prouvé par test_support_access::test_a_refused_commit_gives_no_token "
        "(aucun jeton rendu)"
    ),
    ("DELETE", "/api/v1/platform/support-sessions/{session_id}"): Exempt(
        "COMMIT refusé prouvé par test_support_access::test_a_refused_close_keeps_the_session "
        "(session ouverte, jeton toujours refusé ou accepté selon la base)"
    ),
    # Équipe (ADR 0094) : COMMIT refusé prouvé dans test_platform_team (rien ne change,
    # aucun e-mail ne part, le lien d'invitation reste valable).
    ("POST", "/api/v1/platform/team/invitations"): Exempt(
        "COMMIT refusé prouvé par test_platform_team::test_a_refused_commit_sends_nothing"
    ),
    ("POST", "/api/v1/platform/team/invitations/{invitation_id}/resend"): Exempt(
        "COMMIT refusé prouvé par "
        "test_platform_team::test_a_refused_commit_changes_no_invitation_nor_member"
    ),
    ("DELETE", "/api/v1/platform/team/invitations/{invitation_id}"): Exempt(
        "COMMIT refusé prouvé par "
        "test_platform_team::test_a_refused_commit_changes_no_invitation_nor_member"
    ),
    ("PATCH", "/api/v1/platform/team/{user_id}"): Exempt(
        "COMMIT refusé prouvé par "
        "test_platform_team::test_a_refused_commit_changes_no_invitation_nor_member"
    ),
    ("POST", "/api/v1/platform/auth/accept-invitation"): Exempt(
        "COMMIT refusé prouvé par "
        "test_platform_team::test_a_refused_commit_changes_no_invitation_nor_member"
    ),
    # Double authentification (ADR 0105) : sous coges_app_platform, hors du harnais
    # commerçant. Le COMMIT refusé est prouvé par test_platform_mfa.
    ("POST", "/api/v1/platform/auth/mfa/enrollment"): Exempt(
        "secret proposé sur le jeton intermédiaire seulement, inactif jusqu'au premier code "
        "juste (test_platform_mfa::test_a_wrong_first_code_activates_nothing) : un COMMIT "
        "refusé n'a rien à défaire"
    ),
    ("POST", "/api/v1/platform/auth/mfa/enrollment/confirm"): Exempt(
        "COMMIT refusé prouvé par test_platform_mfa::test_a_refused_commit_keeps_mfa_unchanged "
        "(rien d'activé, aucune session, aucun code de secours)"
    ),
    ("POST", "/api/v1/platform/auth/mfa/verify"): Exempt(
        "COMMIT refusé prouvé par test_platform_mfa::test_a_refused_commit_keeps_mfa_unchanged "
        "(code de secours non consommé, aucune session)"
    ),
    ("POST", "/api/v1/platform/auth/mfa/recovery-codes"): Exempt(
        "COMMIT refusé prouvé par test_platform_mfa::test_a_refused_commit_keeps_mfa_unchanged "
        "(anciens codes toujours valables)"
    ),
    ("POST", "/api/v1/platform/team/{user_id}/mfa-reset"): Exempt(
        "COMMIT refusé prouvé par test_platform_mfa::test_a_refused_commit_keeps_mfa_unchanged "
        "(secret et sessions intacts, aucun e-mail)"
    ),
    ("POST", "/api/v1/auth/password"): Exempt(
        "mot de passe de la personne connectée : sa propre session, couverte par "
        "test_temporary_password_expiry ; aucun argent, aucun stock"
    ),
    # Inscription libre-service (ADR 0118) : aucune entreprise avant l'activation ; le
    # COMMIT refusé de l'activation (rien de créé, aucun e-mail, lien encore valable) est
    # prouvé par test_signup::test_a_refused_commit_creates_nothing_and_sends_nothing.
    ("POST", "/api/v1/auth/signup-requests"): Exempt(
        "demande de la plateforme, sans entreprise ; e-mail enfilé après le COMMIT seulement"
    ),
    ("POST", "/api/v1/auth/signup-requests/verify"): Exempt(
        "activation par lien : COMMIT refusé prouvé par test_signup (rien de créé)"
    ),
    ("POST", "/api/v1/auth/signup-requests/resend"): Exempt(
        "aucune écriture dans l'API : le worker tire le jeton après coup"
    ),
    ("POST", "/api/v1/auth/signup-requests/contact-team"): Exempt(
        "bascule d'une demande vers l'équipe ; table de la plateforme, sans entreprise"
    ),
    ("POST", "/api/v1/platform/signup-requests/{request_id}/activate"): Exempt(
        "même activation que le lien e-mail, une transaction (test_signup : une seule boutique)"
    ),
    ("POST", "/api/v1/platform/signup-requests/{request_id}/reject"): Exempt(
        "décision de l'équipe sur une demande, table de la plateforme, audit dans la même "
        "transaction"
    ),
    ("PUT", "/api/v1/platform/signup-requests/{request_id}/note"): Exempt(
        "note de l'équipe sur une demande, table de la plateforme"
    ),
    ("POST", "/api/v1/auth/legal-acceptance"): Exempt(
        "acceptation des textes légaux par la personne connectée (ADR 0117) : sa propre "
        "ligne, couverte par test_legal_acceptance ; aucun argent, aucun stock"
    ),
    # --- Ventes
    ("POST", "/api/v1/sales"): Critical(lambda w: Call("POST", "/api/v1/sales", {})),
    ("PATCH", "/api/v1/sales/{sale_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/sales/{w.draft_sale()[0]}", {"customer_id": w.customer()})
    ),
    ("POST", "/api/v1/sales/{sale_id}/items"): Critical(
        lambda w: Call(
            "POST",
            f"/api/v1/sales/{w.post('/api/v1/sales', {})['id']}/items",
            {"product_id": w.product(), "qty": "1"},
        )
    ),
    ("PATCH", "/api/v1/sales/{sale_id}/items/{item_id}"): Critical(
        lambda w: (lambda s, i: Call("PATCH", f"/api/v1/sales/{s}/items/{i}", {"qty": "3"}))(
            *_item(w)
        )
    ),
    ("DELETE", "/api/v1/sales/{sale_id}/items/{item_id}"): Critical(
        lambda w: (lambda s, i: Call("DELETE", f"/api/v1/sales/{s}/items/{i}"))(*_item(w))
    ),
    # Vider le panier puis « Annuler » (ADR 0150) : brouillon seulement.
    ("DELETE", "/api/v1/sales/{sale_id}/items"): Critical(
        lambda w: Call("DELETE", f"/api/v1/sales/{w.draft_sale()[0]}/items")
    ),
    ("POST", "/api/v1/sales/{sale_id}/items/restore"): Critical(_restore_items),
    ("POST", "/api/v1/sales/{sale_id}/confirm"): Critical(_confirm),
    ("POST", "/api/v1/sales/{sale_id}/cancel"): Critical(
        lambda w: Call(
            "POST", f"/api/v1/sales/{w.credit_sale()}/cancel", {"reason": "Erreur de saisie"}
        )
    ),
    # Correction (ADR 0119) : vente encaissée à l'instant, donc dans le délai.
    ("POST", "/api/v1/sales/{sale_id}/correct"): Critical(
        lambda w: Call("POST", f"/api/v1/sales/{w.confirmed_sale()[0]}/correct", {})
    ),
    ("POST", "/api/v1/sales/{sale_id}/returns"): Critical(_sale_return),
    ("POST", "/api/v1/sale-returns/{return_id}/refunds"): Critical(_refund),
    # --- Devis (ADR 0136) : aucun argent, aucun stock ; un COMMIT refusé ne laisse rien.
    ("POST", "/api/v1/stock-counts"): Critical(_open_count),
    ("POST", "/api/v1/stock-counts/{count_id}/entries"): Critical(_count_entry),
    ("POST", "/api/v1/stock-counts/{count_id}/import"): Critical(_count_import),
    ("POST", "/api/v1/stock-counts/{count_id}/validate"): Critical(
        lambda w: Call(
            "POST", f"/api/v1/stock-counts/{w.stock_count(counted='17')[0]}/validate", {}
        )
    ),
    ("POST", "/api/v1/stock-counts/{count_id}/abandon"): Critical(
        lambda w: Call("POST", f"/api/v1/stock-counts/{w.stock_count()[0]}/abandon")
    ),
    ("POST", "/api/v1/quotes"): Critical(
        lambda w: Call("POST", "/api/v1/quotes", {"customer_name": "Prospect refusé"})
    ),
    ("PATCH", "/api/v1/quotes/{quote_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/quotes/{w.quote()}", {"note": "Note refusée"})
    ),
    ("POST", "/api/v1/quotes/{quote_id}/status"): Critical(
        lambda w: Call("POST", f"/api/v1/quotes/{w.quote()}/status", {"status": "sent"})
    ),
    ("POST", "/api/v1/quotes/{quote_id}/duplicate"): Critical(
        lambda w: Call("POST", f"/api/v1/quotes/{w.quote()}/duplicate")
    ),
    ("POST", "/api/v1/quotes/{quote_id}/convert"): Critical(
        lambda w: Call("POST", f"/api/v1/quotes/{w.quote(status='sent')}/convert")
    ),
    # --- Bons de livraison (ADR 0136) : un document, aucun argent, aucun stock.
    ("POST", "/api/v1/delivery-notes"): Critical(
        lambda w: Call("POST", "/api/v1/delivery-notes", {"sale_id": w.confirmed_sale()[0]})
    ),
    ("PATCH", "/api/v1/delivery-notes/{note_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/delivery-notes/{w.delivery_note()}", {"note": "Refusé"})
    ),
    ("POST", "/api/v1/delivery-notes/{note_id}/status"): Critical(
        lambda w: Call(
            "POST", f"/api/v1/delivery-notes/{w.delivery_note()}/status", {"status": "in_transit"}
        )
    ),
    # --- Argent
    ("POST", "/api/v1/payments"): Critical(_payment),
    ("POST", "/api/v1/settlements"): Critical(_settlement),
    ("POST", "/api/v1/payments/{payment_id}/cancel"): Critical(
        lambda w: Call(
            "POST", f"/api/v1/payments/{w.payment()}/cancel", {"reason": "Erreur de saisie"}
        )
    ),
    ("POST", "/api/v1/debts"): Critical(
        lambda w: Call(
            "POST",
            "/api/v1/debts",
            {"party_type": "supplier", "supplier_id": w.supplier(), "principal": "15000"},
        )
    ),
    ("POST", "/api/v1/debts/{debt_id}/write-off"): Critical(
        lambda w: Call(
            "POST",
            f"/api/v1/debts/{w.customer_debt()[1]}/write-off",
            {"reason": "Client parti, créance jugée irrécouvrable"},
        )
    ),
    ("POST", "/api/v1/expense-categories"): Critical(
        lambda w: Call(
            "POST", "/api/v1/expense-categories", {"name": f"Charge {w.marker()}", "kind": "fixed"}
        )
    ),
    ("PATCH", "/api/v1/expense-categories/{category_id}"): Critical(
        lambda w: Call(
            "PATCH",
            f"/api/v1/expense-categories/{w.expense_category()}",
            {"name": f"Renommée {w.marker()}"},
        )
    ),
    ("DELETE", "/api/v1/expense-categories/{category_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/expense-categories/{w.expense_category()}")
    ),
    ("POST", "/api/v1/expense-categories/{category_id}/restore"): Critical(
        lambda w: Call(
            "POST",
            f"/api/v1/expense-categories/{w.deleted('expense-categories', w.expense_category())}"
            "/restore",
        )
    ),
    ("POST", "/api/v1/expenses"): Critical(
        lambda w: Call(
            "POST",
            "/api/v1/expenses",
            {
                "category_id": w.expense_category(),
                "label": "Loyer C1",
                "amount": "40000",
                "spent_at": date.today().isoformat(),
            },
        )
    ),
    ("PATCH", "/api/v1/expenses/{expense_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/expenses/{w.expense()}", {"amount": "3000"})
    ),
    ("DELETE", "/api/v1/expenses/{expense_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/expenses/{w.expense()}")
    ),
    # --- Stock
    ("POST", "/api/v1/inventory/movements"): Critical(
        lambda w: Call(
            "POST",
            "/api/v1/inventory/movements",
            {"product_id": w.product(), "qty_delta": "-2", "reason_code": "count_error"},
        )
    ),
    ("POST", "/api/v1/inventory/movements/{movement_id}/reverse"): Critical(
        lambda w: Call("POST", f"/api/v1/inventory/movements/{w.movement()}/reverse")
    ),
    ("POST", "/api/v1/inventory/deliveries"): Critical(_delivery),
    ("POST", "/api/v1/inventory/products"): Critical(_new_product_with_stock),
    ("POST", "/api/v1/inventory/products/{product_id}/purchase-cost"): Critical(_purchase_cost),
    ("POST", "/api/v1/inventory/locations/reserve"): Critical(_activate_reserve),
    ("POST", "/api/v1/inventory/transfers"): Critical(_transfer),
    # --- Référentiels
    ("POST", "/api/v1/products"): Critical(
        lambda w: Call(
            "POST", "/api/v1/products", {"name": f"Produit {w.marker()}", "unit_price": "900"}
        )
    ),
    ("PATCH", "/api/v1/products/{product_id}"): Critical(
        lambda w: Call(
            "PATCH", f"/api/v1/products/{w.product()}", {"name": f"Renommé {w.marker()}"}
        )
    ),
    ("DELETE", "/api/v1/products/{product_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/products/{w.product(stock='0')}")
    ),
    ("POST", "/api/v1/products/{product_id}/prices"): Critical(
        lambda w: Call("POST", f"/api/v1/products/{w.product()}/prices", {"unit_price": "1100.00"})
    ),
    ("POST", "/api/v1/categories"): Critical(
        lambda w: Call("POST", "/api/v1/categories", {"name": f"Rayon {w.marker()}"})
    ),
    ("PATCH", "/api/v1/categories/{category_id}"): Critical(
        lambda w: Call(
            "PATCH", f"/api/v1/categories/{w.category()}", {"name": f"Rayon {w.marker()}"}
        )
    ),
    ("DELETE", "/api/v1/categories/{category_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/categories/{w.category()}")
    ),
    # « Annuler » une suppression (ADR 0150) : la fiche et son journal ensemble.
    ("POST", "/api/v1/categories/{category_id}/restore"): Critical(
        lambda w: Call(
            "POST", f"/api/v1/categories/{w.deleted('categories', w.category())}/restore"
        )
    ),
    ("POST", "/api/v1/customers/{customer_id}/restore"): Critical(
        lambda w: Call("POST", f"/api/v1/customers/{w.deleted('customers', w.customer())}/restore")
    ),
    ("POST", "/api/v1/suppliers/{supplier_id}/restore"): Critical(
        lambda w: Call("POST", f"/api/v1/suppliers/{w.deleted('suppliers', w.supplier())}/restore")
    ),
    ("POST", "/api/v1/customers"): Critical(
        lambda w: Call("POST", "/api/v1/customers", {"name": f"Client {w.marker()}"})
    ),
    ("PATCH", "/api/v1/customers/{customer_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/customers/{w.customer()}", {"phone": "77 123 45 67"})
    ),
    ("DELETE", "/api/v1/customers/{customer_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/customers/{w.customer()}")
    ),
    # Relance WhatsApp notée (ADR 0143) : date, personne et journal ensemble.
    ("POST", "/api/v1/customers/{customer_id}/reminders"): Critical(
        lambda w: Call("POST", f"/api/v1/customers/{w.customer()}/reminders")
    ),
    ("POST", "/api/v1/suppliers"): Critical(
        lambda w: Call("POST", "/api/v1/suppliers", {"name": f"Fournisseur {w.marker()}"})
    ),
    ("PATCH", "/api/v1/suppliers/{supplier_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/suppliers/{w.supplier()}", {"phone": "33 800 00 00"})
    ),
    ("DELETE", "/api/v1/suppliers/{supplier_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/suppliers/{w.supplier()}")
    ),
    ("POST", "/api/v1/imports/{kind}"): Critical(_import_customers),
    # --- Personnes, rôles, réglages
    ("POST", "/api/v1/users"): Critical(
        lambda w: Call(
            "POST",
            "/api/v1/users",
            {
                "email": f"c1-{w.marker()}@example.com",
                "full_name": "Personne C1",
                "role_ids": [role_id(w.client, w.token, "vendeur")],
            },
        )
    ),
    ("PATCH", "/api/v1/users/{user_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/users/{w.user()}", {"full_name": "Nom changé"})
    ),
    ("DELETE", "/api/v1/users/{user_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/users/{w.user()}")
    ),
    ("POST", "/api/v1/users/{user_id}/password"): Critical(
        lambda w: Call("POST", f"/api/v1/users/{w.user()}/password", {})
    ),
    ("POST", "/api/v1/users/{user_id}/roles"): Critical(
        lambda w: Call(
            "POST",
            f"/api/v1/users/{w.user()}/roles",
            {"role_id": role_id(w.client, w.token, "comptable")},
        )
    ),
    ("DELETE", "/api/v1/users/{user_id}/roles/{role_id}"): Critical(
        lambda w: Call(
            "DELETE", f"/api/v1/users/{w.user()}/roles/{role_id(w.client, w.token, 'vendeur')}"
        )
    ),
    ("POST", "/api/v1/roles"): Critical(
        lambda w: Call("POST", "/api/v1/roles", {"name": f"Rôle {w.marker()}"})
    ),
    ("PATCH", "/api/v1/roles/{role_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/roles/{w.role()}", {"description": "Décrit"})
    ),
    ("DELETE", "/api/v1/roles/{role_id}"): Critical(
        lambda w: Call("DELETE", f"/api/v1/roles/{w.role()}")
    ),
    ("PUT", "/api/v1/roles/{role_id}/abilities"): Critical(
        lambda w: Call(
            "PUT",
            f"/api/v1/roles/{role_id(w.client, w.token, 'vendeur')}/abilities",
            {"abilities": ["base", "see", "sell", "cancel_sale"]},
        )
    ),
    ("PATCH", "/api/v1/companies/me"): Critical(
        lambda w: Call("PATCH", "/api/v1/companies/me", {"receipt_footer": f"Merci {w.marker()}"})
    ),
    ("PUT", "/api/v1/companies/me/logo"): Critical(_put_logo),
    ("DELETE", "/api/v1/companies/me/logo"): Critical(_delete_logo),
    # --- Restitution
    ("POST", "/api/v1/exports/sales"): Critical(
        lambda w: Call(
            "POST",
            "/api/v1/exports/sales",
            {"date_from": date.today().isoformat(), "date_to": date.today().isoformat()},
        )
    ),
    ("POST", "/api/v1/exports/pdf"): Critical(
        lambda w: Call(
            "POST",
            "/api/v1/exports/pdf",
            {
                "kind": "cash",
                "date_from": date.today().isoformat(),
                "date_to": date.today().isoformat(),
            },
        )
    ),
    ("POST", "/api/v1/notifications/read-all"): Critical(
        lambda w: (w.notification(), Call("POST", "/api/v1/notifications/read-all"))[1]
    ),
    ("PATCH", "/api/v1/notifications/{notification_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/notifications/{w.notification()}", {"read": True})
    ),
    ("PATCH", "/api/v1/insights/{insight_id}"): Critical(
        lambda w: Call("PATCH", f"/api/v1/insights/{w.insight()}", {"status": "acknowledged"})
    ),
}


def write_routes(openapi: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, operations in openapi["paths"].items()
        for method in operations
        if method in ("post", "put", "patch", "delete")
    }


def company_uuid(value: str | UUID) -> UUID:
    return value if isinstance(value, UUID) else UUID(value)
