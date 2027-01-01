"""Schémas du module Platform.

Les réponses sur les entreprises sont des **listes blanches** : nom, slug, statut,
dates, nombre de comptes. Aucune donnée commerciale de l'entreprise, même agrégée
(lot 26). Les seuls montants sont ceux de l'abonnement que l'entreprise paie à CoGes
(ADR 0091). Un test vérifie les clés exactes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.money import Amount

CompanyStatus = Literal["trial", "active", "suspended"]
PlatformRole = Literal["administrator", "support"]


class PlatformLoginRequest(BaseModel):
    """Connexion de l'équipe : e-mail et mot de passe, aucune entreprise."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class PlatformTokenResponse(BaseModel):
    """Le refresh token part en cookie `httpOnly`, jamais dans le corps."""

    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: str = "bearer"
    expires_in: int


MfaStep = Literal["enroll", "verify"]


class PlatformLoginStep(BaseModel):
    """Mot de passe accepté : la session n'est ouverte qu'après le code (ADR 0105).

    `challenge_token` est le jeton intermédiaire : 5 minutes, une seule fois, et rien
    d'autre que l'étape annoncée (`enroll` : aucune double authentification encore,
    seul l'enrôlement est ouvert ; `verify` : le code de l'application ou de secours).
    """

    model_config = ConfigDict(extra="forbid")

    step: MfaStep
    challenge_token: str
    expires_in: int


class MfaChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_token: str = Field(min_length=20, max_length=200)


class MfaEnrollment(BaseModel):
    """Le secret proposé, montré pendant l'enrôlement seulement, jamais après."""

    model_config = ConfigDict(extra="forbid")

    secret: str
    otpauth_uri: str
    #: QR code du lien `otpauth://`, en SVG autonome (aucune ressource extérieure).
    qr_svg: str
    account: str
    issuer: str


class MfaCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_token: str = Field(min_length=20, max_length=200)
    code: str = Field(min_length=6, max_length=12)


class MfaVerifyRequest(BaseModel):
    """Le code de l'application, ou un code de secours : l'un des deux exactement."""

    model_config = ConfigDict(extra="forbid")

    challenge_token: str = Field(min_length=20, max_length=200)
    code: str | None = Field(default=None, min_length=6, max_length=12)
    recovery_code: str | None = Field(default=None, min_length=8, max_length=20)

    @model_validator(mode="after")
    def _exactly_one(self) -> MfaVerifyRequest:
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("Donnez le code de l'application ou un code de secours.")
        return self


class MfaActivated(BaseModel):
    """Double authentification active : la session, et les codes de secours **une fois**."""

    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    recovery_codes: list[str]


class RecoveryCodesRegenerate(BaseModel):
    """Régénérer exige un code de l'application : une session laissée ouverte ne suffit
    pas à s'approprier les codes de secours."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=12)


class RecoveryCodes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recovery_codes: list[str]


class MfaReset(BaseModel):
    """Réinitialiser la double authentification d'un collègue : la raison est exigée."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)


class PlatformMe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    display_name: str
    role: PlatformRole
    mfa_enabled_at: datetime | None
    #: Codes de secours encore utilisables (0 à 10).
    recovery_codes_left: int


#: Tri de la liste (ADR 0163) : inscriptions récentes, boutiques les plus inactives
#: (« jamais » en tête), plus gros catalogues.
CompanySort = Literal["recent", "last_sale", "products"]


class CompanySummary(BaseModel):
    """Une ligne de la liste des entreprises."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    slug: str
    status: CompanyStatus
    created_at: datetime
    user_count: int
    #: Dernière ligne de son journal d'audit ; `None` : aucune encore.
    last_activity_at: datetime | None
    #: Chiffres d'usage (ADR 0163) : ni nombre de ventes, ni montant.
    plan_name: str | None
    active_products: int
    #: Limite effective d'articles actifs ; `None` : sans limite (ADR 0162).
    max_products: int | None
    photo_count: int
    #: Dernière vente confirmée ; `None` : jamais vendu.
    last_sale_at: datetime | None
    #: Jours du calendrier de la boutique depuis cette vente (0 : aujourd'hui).
    days_since_last_sale: int | None


class CompanyPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CompanySummary]
    page: int
    page_size: int
    total: int


class CompanyUser(BaseModel):
    """Un compte de l'entreprise : qui, quels rôles, dernière connexion."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    full_name: str
    roles: list[str]
    is_active: bool
    last_login_at: datetime | None


class CompanyDetail(CompanySummary):
    users: list[CompanyUser]


class CompanyStatusUpdate(BaseModel):
    """Suspendre ou réactiver. `trial` n'est jamais une cible ici (422)."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "suspended"]
    reason: str = Field(min_length=3, max_length=500)


# ------------------------------------------------------------ abonnements (ADR 0091)

SubscriptionStatus = Literal["trial", "active", "past_due", "suspended"]
#: Ce que l'équipe peut poser à la main : l'essai ne naît qu'avec l'entreprise.
SettableSubscriptionStatus = Literal["active", "past_due", "suspended"]
PaymentMethod = Literal["wave", "orange_money", "cash", "bank_transfer"]


#: Un mois, 6 mois (sans remise, ADR 0134) ou un an (-10 %, ADR 0132).
PeriodMonths = Literal[1, 6, 12]


#: Plus grande exception d'articles qui s'accorde (ADR 0162).
MAX_PRODUCTS_OVERRIDE = 100_000


class PlanRead(BaseModel):
    """Une offre. `max_users` à `None` : pas de plafond (palier « sur devis »)."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    code: str
    name: str
    price_fcfa: Amount | None
    #: Prix de 6 mois (6 fois le mois, sans remise), écrit en base ; `None` : pas de
    #: paiement par 6 mois (ADR 0134).
    semiannual_price_fcfa: Amount | None
    #: Prix d'un an (-10 %), écrit en base ; `None` : pas de paiement annuel.
    annual_price_fcfa: Amount | None
    max_users: int | None
    #: Articles actifs permis ; `None` : sans limite (ADR 0162).
    max_products: int | None
    features: list[str]
    is_orderable: bool


class SubscriptionPaymentRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    amount_fcfa: Amount
    paid_at: datetime
    method: PaymentMethod
    note: str | None
    period_months: PeriodMonths
    recorded_at: datetime


class SubscriptionDetail(BaseModel):
    """L'abonnement d'une entreprise, ses comptes actifs et ses derniers paiements."""

    model_config = ConfigDict(extra="forbid")

    company_id: UUID
    plan: PlanRead
    status: SubscriptionStatus
    trial_ends_at: datetime | None
    started_at: datetime
    current_period_end: datetime | None
    active_users: int
    #: Licence sur site (ADR 0125).
    is_license: bool
    #: Droits acquis (ADR 0132), en plus de ceux de l'offre.
    extra_features: list[str]
    #: Plafond acquis ; `None` : celui de l'offre.
    max_users_override: int | None
    #: Plafond effectif : le plafond acquis s'il existe, sinon celui de l'offre.
    max_users: int | None
    #: Exception à la limite d'articles ; `None` : celle de l'offre (ADR 0162).
    max_products_override: int | None
    #: Limite effective d'articles actifs ; `None` : sans limite.
    max_products: int | None
    #: Relances (ADR 0133) : dernière étape envoyée par la tâche de nuit, pour quelle
    #: échéance, et quand ; `None` : rien envoyé pour l'échéance en cours.
    reminder_stage: Literal["eve", "due", "last", "suspended"] | None
    reminder_for_end: datetime | None
    reminder_at: datetime | None
    #: Les 50 plus récents ; `payments_total` les compte tous.
    payments: list[SubscriptionPaymentRead]
    payments_total: int


class SubscriptionUpdate(BaseModel):
    """Changer d'offre, de statut, ou les deux ; la raison va au journal."""

    model_config = ConfigDict(extra="forbid")

    plan_code: str | None = Field(default=None, min_length=1, max_length=40)
    status: SettableSubscriptionStatus | None = None
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _something_changes(self) -> SubscriptionUpdate:
        if self.plan_code is None and self.status is None:
            raise ValueError("Donnez une offre ou un statut.")
        return self


class AcquiredRightsUpdate(BaseModel):
    """Droits acquis d'une boutique (administrateur, ADR 0132). Remplace l'existant ;
    la raison va au journal."""

    model_config = ConfigDict(extra="forbid")

    extra_features: list[str] = Field(max_length=20)
    max_users_override: int | None = Field(default=None, ge=1, le=1000)
    #: Absent : l'exception en place ne change pas ; `null` : elle est retirée (ADR 0162).
    max_products_override: int | None = Field(default=None, ge=1, le=MAX_PRODUCTS_OVERRIDE)
    reason: str = Field(min_length=3, max_length=500)


class SubscriptionPaymentCreate(BaseModel):
    """Paiement reçu hors CoGes, déclaré par l'équipe. Montant en chaîne, jamais en float."""

    model_config = ConfigDict(extra="forbid")

    amount_fcfa: Amount

    @field_validator("amount_fcfa")
    @classmethod
    def _positive(cls, value: Decimal) -> Decimal:
        if value <= 0 or value >= Decimal("1e12"):
            raise ValueError("Le montant doit être positif.")
        return value

    paid_at: datetime
    method: PaymentMethod
    note: str | None = Field(default=None, max_length=500)
    #: Un mois, 6 mois ou un an (-10 %) ; le montant doit être celui de l'offre
    #: (ADR 0132, 0134).
    period_months: PeriodMonths = 1

    @field_validator("paid_at")
    @classmethod
    def _aware_and_past(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("La date doit porter son fuseau.")
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Un paiement ne peut pas être daté dans le futur.")
        return value


class SubscriptionExtend(BaseModel):
    """« Prolonger » (ADR 0133) : N jours ajoutés à l'échéance, raison obligatoire."""

    model_config = ConfigDict(extra="forbid")

    days: int = Field(ge=1, le=90)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if len(value.strip()) < 3:
            raise ValueError("Donnez la raison de la prolongation.")
        return value


ReminderStage = Literal["eve", "due", "last", "suspended"]


class ReminderContact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str
    phone: str | None


class ReminderItem(BaseModel):
    """Une boutique « à relancer » (ADR 0133) : l'étape du jour et de quoi l'écrire."""

    model_config = ConfigDict(extra="forbid")

    company_id: UUID
    name: str
    slug: str
    status: SubscriptionStatus
    kind: Literal["trial", "paid"]
    #: L'étape du calendrier ce jour-là (`suspended` : déjà mise en pause).
    stage: ReminderStage
    #: La dernière étape déjà envoyée par la tâche de nuit pour cette échéance.
    sent_stage: ReminderStage | None
    ends_at: datetime
    pause_on: date
    plan_name: str
    #: Le message de l'étape, prérempli dans le lien WhatsApp (modifiable avant l'envoi).
    message: str
    #: Les gérants actifs et leur téléphone.
    contacts: list[ReminderContact]


class ReminderList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    computed_at: datetime
    items: list[ReminderItem]


# ---------------------------------------------------------- statistiques (ADR 0093)

StatsPeriod = Literal["current_month", "previous_month", "custom"]
StatsGranularity = Literal["month", "week"]


class CompanyStatusCounts(BaseModel):
    """Entreprises non supprimées, par statut d'accès ; `total` en est la somme."""

    model_config = ConfigDict(extra="forbid")

    trial: int
    active: int
    suspended: int
    total: int


class PlanBreakdown(BaseModel):
    """Une offre et ses entreprises, d'après l'**abonnement** : les essais (tous sur
    Pro) à part des payantes (`active` et `past_due`), pour ne pas gonfler l'offre."""

    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    trial: int
    paying: int
    suspended: int
    total: int


class StatsOverview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    computed_at: datetime
    companies: CompanyStatusCounts
    #: Comptes commerçants actifs et non supprimés, toutes entreprises vivantes confondues.
    active_users: int
    plans: list[PlanBreakdown]
    #: Entreprises sans abonnement (aucune attendue : l'essai naît avec l'entreprise).
    without_subscription: int


class RevenueRead(BaseModel):
    """Somme des paiements **déclarés reçus** sur la période, jamais un revenu théorique
    tiré des offres en cours. Jours de `start` à `end` compris, heure de Dakar."""

    model_config = ConfigDict(extra="forbid")

    period: StatsPeriod
    start: date
    end: date
    timezone: str
    total_fcfa: Amount
    payment_count: int
    computed_at: datetime


class SignupBucket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date
    end: date
    count: int


class SignupsRead(BaseModel):
    """Nouvelles entreprises (non supprimées) sur 12 mois ou 52 semaines ; la dernière
    période est celle en cours, les périodes vides valent 0."""

    model_config = ConfigDict(extra="forbid")

    granularity: StatsGranularity
    timezone: str
    computed_at: datetime
    buckets: list[SignupBucket]
    total: int


# ------------------------------------------------- accès support encadré (ADR 0092)

#: Durées proposées, en minutes : de 30 min à 4 h (la base vérifie aussi les 4 h).
SUPPORT_MIN_MINUTES = 30
SUPPORT_DEFAULT_MINUTES = 120
SUPPORT_MAX_MINUTES = 240


class SupportSessionCreate(BaseModel):
    """Bris de glace : le « pourquoi » est obligatoire, la durée bornée."""

    model_config = ConfigDict(extra="forbid")

    justification: str = Field(min_length=10, max_length=1000)
    duration_minutes: int = Field(
        default=SUPPORT_DEFAULT_MINUTES, ge=SUPPORT_MIN_MINUTES, le=SUPPORT_MAX_MINUTES
    )

    @field_validator("justification")
    @classmethod
    def _meaningful(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Expliquez en quelques mots pourquoi l'accès est nécessaire.")
        return cleaned


class SupportSessionRead(BaseModel):
    """Une session vue par l'équipe : qui l'a ouverte, pourquoi, quand."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    company_id: UUID
    opened_by: str
    opened_by_me: bool
    justification: str | None
    started_at: datetime
    expires_at: datetime
    ended_at: datetime | None
    is_open: bool


class SupportSessionList(BaseModel):
    """La session en cours (au plus une) et les dernières, ouverte comprise."""

    model_config = ConfigDict(extra="forbid")

    active: SupportSessionRead | None
    recent: list[SupportSessionRead]


class SupportAccessToken(BaseModel):
    """Le jeton de support : il ne vaut que pour cette session, en lecture seule."""

    model_config = ConfigDict(extra="forbid")

    session: SupportSessionRead
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


# ------------------------------------------------------- équipe et accès (ADR 0094)

#: Politique de mot de passe de l'équipe, la même que la CLI (`create_platform_user`).
PLATFORM_PASSWORD_MIN = 12
_EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class TeamMember(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    display_name: str
    role: PlatformRole
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime
    #: Le compte qui regarde : l'écran ne lui propose ni suspension ni changement de profil.
    is_me: bool
    #: Double authentification active (ADR 0105) ; `False` : enrôlement attendu.
    mfa_enabled: bool


class TeamInvitation(BaseModel):
    """Une invitation en attente : ni acceptée, ni révoquée, ni échue."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    display_name: str
    role: PlatformRole
    created_at: datetime
    expires_at: datetime
    invited_by_name: str


class TeamList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    members: list[TeamMember]
    invitations: list[TeamInvitation]


class TeamSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    computed_at: datetime
    members: int
    active: int
    suspended: int
    pending_invitations: int
    #: En attente et échues dans les 24 h.
    expiring_invitations: int


class InvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254, pattern=_EMAIL_PATTERN)
    display_name: str = Field(min_length=1, max_length=120)
    role: PlatformRole

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("display_name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Le nom ne peut pas être vide.")
        return value.strip()


class InvitationIssued(BaseModel):
    """`invitation_url` n'est rendu qu'une fois, quand aucun e-mail ne peut partir."""

    model_config = ConfigDict(extra="forbid")

    invitation: TeamInvitation
    email_sent: bool
    invitation_url: str | None


class InvitationAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=PLATFORM_PASSWORD_MIN, max_length=128)


class TeamMemberUpdate(BaseModel):
    """Changer le profil, suspendre ou réactiver. Une suspension exige sa raison."""

    model_config = ConfigDict(extra="forbid")

    role: PlatformRole | None = None
    is_active: bool | None = None
    reason: str | None = Field(default=None, min_length=3, max_length=500)

    @model_validator(mode="after")
    def _coherent(self) -> TeamMemberUpdate:
        if self.role is None and self.is_active is None:
            raise ValueError("Donnez un profil ou un statut.")
        if self.is_active is False and not (self.reason and self.reason.strip()):
            raise ValueError("Une suspension demande sa raison.")
        return self


MerchantUserStatus = Literal["active", "deactivated", "company_suspended"]
MerchantUserSort = Literal["name", "-name", "last_login", "-last_login"]


class MerchantUser(BaseModel):
    """Un compte commerçant, en lecture seule : colonnes accordées par 0026 seulement."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    full_name: str
    email: str | None
    company_id: UUID
    company_name: str
    roles: list[str]
    status: MerchantUserStatus
    last_login_at: datetime | None


class MerchantUserPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[MerchantUser]
    page: int
    page_size: int
    total: int


AuditAction = Literal["login", "update", "insert", "cancel", "export", "erase"]


class AuditEntry(BaseModel):
    """Une ligne du journal de la plateforme ; `diff` passe par une liste blanche."""

    model_config = ConfigDict(extra="forbid")

    id: int
    occurred_at: datetime
    actor_id: UUID | None
    actor_name: str | None
    action: AuditAction
    entity_table: str
    entity_id: UUID | None
    #: Le compte ou l'invité visé, quand la ligne parle de l'équipe.
    entity_name: str | None
    target_company_id: UUID | None
    target_company_name: str | None
    diff: dict[str, Any]


class AuditPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AuditEntry]
    page: int
    page_size: int
    total: int


class Capability(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str


class ProfileRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: PlatformRole
    label: str
    description: str
    capabilities: list[Capability]


class TrialEnding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: UUID
    name: str
    trial_ends_at: datetime


class SuspendedCompany(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: UUID
    name: str


class ExpiringInvitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    display_name: str
    expires_at: datetime


SecurityEventKind = Literal["new_device", "recovery_code_used", "mfa_enabled", "mfa_reset"]


class SecurityEvent(BaseModel):
    """Un signal de sécurité de l'équipe (ADR 0105), sur 7 jours. Jamais de secret."""

    model_config = ConfigDict(extra="forbid")

    kind: SecurityEventKind
    platform_user_id: UUID | None
    display_name: str
    #: « Firefox · Linux » pour un nouvel appareil ; sinon `None`.
    device: str | None
    occurred_at: datetime


class AttentionRead(BaseModel):
    """Ce qui demande une action, dès l'ouverture du tableau de bord."""

    model_config = ConfigDict(extra="forbid")

    computed_at: datetime
    #: Essais qui finissent dans les 7 jours.
    trials_ending: list[TrialEnding]
    #: Les 20 plus récentes ; `suspended_total` les compte toutes.
    suspended_companies: list[SuspendedCompany]
    suspended_total: int
    #: Boutiques « à relancer » (ADR 0133) : de J-1 à J+3, et en pause depuis < 7 jours.
    reminders: int
    #: Invitations en attente qui échoient dans les 24 h.
    expiring_invitations: list[ExpiringInvitation]
    #: Nouveaux appareils, codes de secours utilisés, enrôlements et réinitialisations
    #: de la double authentification des 7 derniers jours (ADR 0105), 20 au plus.
    security_events: list[SecurityEvent]
