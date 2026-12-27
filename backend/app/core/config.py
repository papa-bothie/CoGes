"""Configuration de l'application, lue exclusivement depuis l'environnement.

Quatre DSN distincts, jamais interchangeables :

* ``database_url_owner``     — rôle propriétaire du schéma, **migrations Alembic uniquement** ;
* ``database_url_app``       — rôle ``coges_app``, ni superuser ni ``BYPASSRLS``, pas de DELETE ;
* ``database_url_relay``     — rôle ``coges_relay``, aucun privilège de table : il n'appelle que
  trois fonctions ``SECURITY DEFINER`` (ADR 0032) ;
* ``database_url_analytics`` — rôle ``coges_analytics``, seul autorisé à ``DELETE``, et seulement
  sur des projections reconstruisibles ;
* ``database_url_platform``  — rôle ``coges_app_platform``, administration de la plateforme :
  métadonnées des entreprises colonne par colonne, aucune table commerciale (ADR 0089).

Aucun secret n'est journalisé : les valeurs sensibles sont des ``SecretStr``.
"""

import base64
import binascii
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.webpush import vapid_problem

# backend/app/core/config.py -> backend/app/core -> backend/app -> backend -> racine
REPO_ROOT = Path(__file__).resolve().parents[3]

#: HMAC-SHA256 : une clé plus courte que sa sortie affaiblit la signature.
MIN_JWT_SECRET_LENGTH = 32


#: Environnements où les défauts de développement restent acceptés.
DEVELOPMENT_ENVS = ("local", "ci")
#: Cloudflare Access (ADR 0104) : domaine d'équipe et AUD d'une application.
ACCESS_TEAM_DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com")
ACCESS_AUD = re.compile(r"[0-9a-f]{64}")
#: Clé de la double authentification en `local` et `ci` seulement : publique, comme le
#: secret JWT de développement.
DEVELOPMENT_MFA_KEY = b"coges-mfa-development-key-000000"


def decode_mfa_key(value: str) -> bytes | None:
    """32 octets en base64url (avec ou sans « = »), sinon `None`."""
    try:
        key = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, binascii.Error):
        return None
    if len(key) != 32 or base64.urlsafe_b64encode(key).decode().rstrip("=") != value.rstrip("="):
        return None
    return key


class MissingCliUrlError(RuntimeError):
    """Commande d'effacement lancée là où son adresse n'est pas posée (ADR 0154)."""


class Settings(BaseSettings):
    """Paramètres du processus (API ou worker)."""

    model_config = SettingsConfigDict(
        env_prefix="COGES_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        # Un secret collé dans GitHub ou Vercel garde souvent son retour à la ligne :
        # un DSN terminé par « \n » ferait échouer la connexion de façon obscure.
        str_strip_whitespace=True,
    )

    env: Literal["local", "ci", "staging", "production"] = "local"

    # DSN applicatif : le seul que l'API utilise. Absent du seul relais, qui ne tourne
    # que sous `coges_relay` (ADR 0032) : `require_app_url` échoue alors à l'usage.
    database_url_app: str | None = None
    # DSN propriétaire : requis seulement pour migrer, absent en production applicative.
    database_url_owner: str | None = None
    # DSN des workers : absents d'un déploiement API-seule, requis dans l'image worker.
    database_url_relay: str | None = None
    database_url_analytics: str | None = None
    # DSN de l'administration (`/api/v1/platform/*`, ADR 0089). Absent : ces routes
    # échouent à l'usage, le reste de l'API n'en sait rien.
    database_url_platform: str | None = None
    # DSN des commandes suspend-subscription, export-company et erase-company (ADR 0154),
    # rôle `coges_cli`. Conteneur worker seulement : l'API déployée refuse de démarrer avec.
    database_url_cli: str | None = None
    # Bases de test, alimentées par la suite pytest.
    test_database_url_owner: str | None = None
    test_database_url_app: str | None = None
    test_database_url_relay: str | None = None
    test_database_url_analytics: str | None = None
    test_database_url_platform: str | None = None
    test_database_url_cli: str | None = None

    redis_url: str = "redis://localhost:6379/0"

    # --- Relais de l'outbox (ADR 0032) ---
    # Lot réclamé par passage. Trop grand, une panne de Redis consomme une tentative
    # sur trop d'événements à la fois ; trop petit, la latence monte.
    outbox_batch_size: int = Field(default=100, ge=1, le=1000)
    # Pause quand la file est vide. Le relais n'est pas réveillé par NOTIFY : il
    # sonde, et c'est ce qui le rend insensible à une déconnexion (ADR 0032).
    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)
    # Plafond de tentatives. `business_events` porte un CHECK `attempts <= 10` : ce
    # réglage ne peut pas le dépasser, il peut seulement être plus prudent.
    outbox_max_attempts: int = Field(default=10, ge=1, le=10)
    # Plafond du back-off exponentiel après un échec de publication.
    outbox_backoff_max_seconds: float = Field(default=60.0, gt=0, le=600)
    # Plafond de l'espacement des passages quand la file est vide (ADR 0040). Égal à
    # l'intervalle de sondage par défaut : aucun espacement. 600 en préproduction sur
    # l'offre gratuite de Neon, pour que la base s'endorme entre deux passages.
    outbox_idle_max_seconds: float = Field(default=1.0, gt=0, le=3600)

    # --- Restitution ---
    # Cache court par tenant, invalidé par événement (décision 14). Jamais sur le
    # chemin critique : une panne de Redis fait recalculer, pas échouer.
    dashboard_cache_ttl_seconds: int = Field(default=60, ge=0, le=3600)
    # Fenêtre de déduplication des alertes : un même fait ne réveille pas deux fois
    # la même personne dans la journée.
    notification_dedupe_hours: int = Field(default=24, ge=1, le=168)

    # --- CoGes Intelligence (ADR 0035) ---
    # Artefacts de modèle, hors base (§ 6) : volume du conteneur worker. L'API ne le
    # lit jamais — elle ne sert que `forecasts` et `insights`.
    ml_artifacts_dir: Path = Path("/var/lib/coges/ml")

    # 32 octets minimum : en deçà, PyJWT avertit que la clé est trop courte pour
    # HMAC-SHA256 (RFC 7518 § 3.2).
    jwt_secret: SecretStr = SecretStr("change-me-" + "0" * 32)
    jwt_access_ttl_seconds: int = Field(default=900, ge=60)
    # 7 jours (ADR 0006). Le cookie de rafraîchissement lit la même valeur.
    jwt_refresh_ttl_seconds: int = Field(default=604_800, ge=3600)

    default_currency: str = Field(default="XOF", pattern="^[A-Z]{3}$")
    default_timezone: str = "Africa/Dakar"

    # Pool borné : une connexion physique ne doit jamais être partagée au milieu
    # d'une transaction (Diagramme 8, étape 4).
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_pool_timeout_seconds: int = Field(default=10, ge=1)
    db_pool_recycle_seconds: int = Field(default=1800, ge=60)
    db_echo: bool = False
    # Pooler externe en mode transaction (Neon, Diagramme 8 étape 4). Le pool local
    # disparaît (`NullPool`) et psycopg ne prépare plus de requêtes côté serveur :
    # une requête préparée ne survit pas au changement de connexion physique.
    db_pooler: Literal["none", "transaction"] = "none"

    # --- Sécurité HTTP (ADR 0042) ---
    # Origines autorisées à appeler l'API depuis un navigateur, séparées par des
    # virgules. Vide : aucune (CORS fermé).
    cors_origins: str = ""
    # Corps de requête maximal, en octets. Les imports ont leur propre plafond, sous
    # la limite de 4,5 Mo des fonctions Vercel.
    max_body_bytes: int = Field(default=1_048_576, ge=1024)
    max_import_bytes: int = Field(default=4_194_304, ge=1024, le=4_500_000)
    # Limitation de débit par minute (décision 16). 0 désactive le compteur.
    rate_limit_ip_per_minute: int = Field(default=300, ge=0)
    rate_limit_tenant_per_minute: int = Field(default=1200, ge=0)
    rate_limit_login_per_minute: int = Field(default=10, ge=0)
    # Freinage progressif par compte (ADR 0078) : au-delà de `free_failures` échecs dans
    # la fenêtre, attente de 1 min doublée à chaque nouvel échec, `max_wait` au plus.
    # Une alerte part vers le gérant à `alert_after` échecs d'un compte réel.
    login_throttle_free_failures: int = Field(default=5, ge=1)
    login_throttle_window_minutes: int = Field(default=15, ge=1)
    login_throttle_max_wait_minutes: int = Field(default=30, ge=1)
    login_throttle_alert_after: int = Field(default=10, ge=1)
    # Plafond du compteur en mémoire quand Redis manque (ADR 0078, mode dégradé).
    login_throttle_memory_keys: int = Field(default=10_000, ge=100)

    # --- Administration de la plateforme (ADR 0089) ---
    # Adresse de l'équipe prévenue des échecs de connexion répétés sur un compte
    # plateforme (il n'y a pas de « gérant » à ce niveau).
    platform_alert_email: str | None = None
    # Adresse publique de l'administration (ADR 0094) : les liens d'invitation y mènent.
    # Sur le VPS, `https://admin.<COGES_DOMAIN>`, posée par le compose.
    admin_url: str = "http://localhost:3200"

    # --- Cloudflare Access devant l'administration (ADR 0104) ---
    # Domaine d'équipe (`<nom>.cloudflareaccess.com`) et AUD de l'application. Les deux
    # posés : toute requête `/api/v1/platform/*` exige un `Cf-Access-Jwt-Assertion`
    # valide (403 sinon). Les deux vides : aucun contrôle (poste, CI, mode `ip` du VPS).
    access_team_domain: str | None = None
    access_aud: str | None = None
    # Adresse des clés publiques, pour les parcours e2e seulement (clé de test servie en
    # local) : refusée hors `local` et `ci`. Vide : celle de l'équipe.
    access_certs_url: str | None = None

    # --- Double authentification de l'administration (ADR 0105) ---
    # Clé maîtresse : 32 octets aléatoires en base64url (`openssl rand -base64 32 | tr
    # '+/' '-_'`). Elle chiffre les secrets TOTP au repos et signe les codes de secours ;
    # la perdre oblige chaque membre de l'équipe à réenrôler. Exigée par l'API hors
    # `local` et `ci` (`require_mfa_encryption_key`), où une clé de développement sert.
    mfa_encryption_key: SecretStr | None = None

    # --- Envoi d'e-mails (ADR 0089) ---
    # Sans hôte, aucun envoi : le message est journalisé (sans destinataire) et sauté.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    # Vide : l'adresse par défaut de `app/core/mailer.py`.
    smtp_from: str | None = None
    # STARTTLS sur le port de soumission ; à couper seulement pour un relais local.
    smtp_starttls: bool = True
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # --- Notifications sur le téléphone (Web Push, ADR 0120) ---
    # Les trois ensemble, ou aucune : sans elles, le bouton « Activer les notifications »
    # n'apparaît pas et rien n'est envoyé. Clés en base64url (P-256 brute), tirées par
    # `python -m app.cli generate-vapid-keys`. La privée ne quitte jamais le serveur.
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    # « mailto:equipe@… » ou une adresse https:// : le service de push sait qui écrire.
    vapid_subject: str | None = None
    # Plafonds par personne (ADR 0120) : appareils vivants, notifications par heure.
    push_max_devices: int = Field(default=5, ge=1, le=20)
    push_max_per_hour: int = Field(default=30, ge=1, le=500)
    push_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # --- Photos des articles (Cloudinary, ADR 0121) ---
    # Les trois ensemble, ou aucune : sans elles, la photo est simplement indisponible. Le
    # secret ne quitte jamais le serveur ; le navigateur ne parle jamais à l'API Cloudinary.
    cloudinary_cloud_name: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    cloudinary_api_key: str | None = Field(default=None, pattern=r"^[0-9]{6,32}$")
    cloudinary_api_secret: SecretStr | None = None
    # Adresse de l'API : un faux Cloudinary local pour les parcours e2e, en local et en CI
    # seulement (refusée ailleurs).
    cloudinary_api_base: str = "https://api.cloudinary.com"
    cloudinary_timeout_seconds: float = Field(default=20.0, gt=0, le=120)

    # --- Inscription libre-service (lot 30, ADR 0118) ---
    # Éteinte par défaut : routes publiques en 404, aucun lien « Créer ma boutique ».
    signup_enabled: bool = False
    # Clé du HMAC qui remplace l'IP d'une demande (et les compteurs par numéro et par
    # e-mail) : 32 caractères au moins. Un sha256 sans clé d'une IPv4 se retrouve en
    # quelques minutes. Exigée dès que l'inscription est ouverte (`check_runtime_env.py`).
    signup_ip_hash_key: SecretStr | None = None
    # Adresse publique de la boutique (liens des e-mails) ; sur le VPS, posée par le compose.
    merchant_url: str = "http://localhost:3000"
    # Numéro WhatsApp du support, chiffres seuls, montré après une demande sans e-mail et
    # dans l'e-mail de bienvenue ; le même que celui de la vitrine (`content/vitrine.ts`).
    support_whatsapp: str = Field(default="221781811756", pattern=r"^[1-9][0-9]{6,14}$")
    # Durées (ADR 0118) : lien e-mail, bascule vers l'équipe, abandon, effacement.
    signup_token_ttl_hours: int = Field(default=24, ge=1)
    signup_team_after_hours: int = Field(default=48, ge=1)
    signup_abandon_after_days: int = Field(default=7, ge=1)
    signup_purge_after_days: int = Field(default=30, ge=1)
    # Limites (Redis, fermées si Redis manque) et plafonds.
    signup_ip_per_hour: int = Field(default=5, ge=1)
    signup_ip_per_day: int = Field(default=20, ge=1)
    signup_phone_per_day: int = Field(default=3, ge=1)
    signup_email_per_day: int = Field(default=3, ge=1)
    signup_global_per_hour: int = Field(default=30, ge=1)
    # Au-delà, les nouvelles demandes avec e-mail passent par l'équipe, et l'équipe est
    # prévenue : jamais un refus silencieux.
    signup_auto_per_day: int = Field(default=50, ge=1)
    signup_resend_interval_seconds: int = Field(default=60, ge=1)
    signup_resend_per_day: int = Field(default=5, ge=1)

    # Durée de vie d'un mot de passe provisoire (ADR 0078), en heures.
    temp_password_ttl_hours: int = Field(default=48, ge=1)

    # Derrière Caddy (VPS, ADR 0083), l'adresse du client arrive dans `X-Forwarded-For`,
    # que Caddy réécrit. En local, l'en-tête viendrait du client : on l'ignore.
    trust_proxy_headers: bool = False

    # --- Observabilité ---
    # DSN Sentry : absent, Sentry reste inactif (développement, CI).
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0, le=1)

    # --- Version minimale du front (ADR 0102) ---
    # `X-CoGes-Front` sous cette version ⇒ 426 `front_outdated`, qui fait mettre à jour
    # l'application à un moment sûr. Vide : aucun refus (réglé au déploiement, quand une
    # incompatibilité est retirée après les 14 jours de compatibilité).
    min_front_version: str = ""

    # --- Surveillance des workers (ADR 0077) ---
    # Jeton de `GET /system/workers`. Absent : la route répond 404, comme si elle
    # n'existait pas.
    ops_token: SecretStr | None = None
    # Retard toléré du plus vieil événement en attente. 600 s en production ; 900 s en
    # préproduction, où le relais espace ses passages jusqu'à 600 s (ADR 0040).
    ops_outbox_max_lag_seconds: int = Field(default=600, gt=0, le=86400)
    # Pings « homme mort » : `{"nom de tâche": "url"}` en JSON. Absent ou vide : aucun
    # ping (le compose des workers transmet une chaîne vide quand rien n'est configuré).
    job_ping_urls: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)

    # --- Heure figée (ADR 0065) ---
    # Pour comparer le front à la maquette v2 au pixel près : « aujourd'hui » devient ce
    # moment (`2026-10-06T10:45:00+00:00`) dans les lectures métier (`app/core/clock.py`).
    # Seulement en `local` et en `ci` : refusé au démarrage partout ailleurs.
    frozen_now: AwareDatetime | None = None

    @field_validator("jwt_secret")
    @classmethod
    def _secret_is_long_enough(cls, value: SecretStr) -> SecretStr:
        """Refuse au démarrage une clé de signature trop courte."""
        if len(value.get_secret_value()) < MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                f"COGES_JWT_SECRET doit faire au moins {MIN_JWT_SECRET_LENGTH} caractères."
            )
        return value

    @field_validator("job_ping_urls", mode="before")
    @classmethod
    def _ping_urls_from_json(cls, value: Any) -> Any:
        if isinstance(value, str):
            return json.loads(value) if value.strip() else {}
        return value

    @field_validator("job_ping_urls")
    @classmethod
    def _ping_urls_are_http(cls, value: dict[str, str]) -> dict[str, str]:
        """Refuse au démarrage une URL de ping qui ne serait pas HTTP(S)."""
        for job, url in value.items():
            if not url.startswith(("https://", "http://")):
                raise ValueError(f"COGES_JOB_PING_URLS : l'URL de « {job} » doit être HTTP(S).")
        return value

    @model_validator(mode="after")
    def _development_secret_only_in_local_and_ci(self) -> "Settings":
        """Refuse au démarrage un secret JWT de modèle hors `local` et `ci` (ADR 0087).

        Le défaut est dans le dépôt, donc public ; « CHANGE-ME-… » est celui des
        modèles de fichiers d'environnement. Signer des jetons avec l'un ou l'autre,
        c'est laisser n'importe qui en fabriquer.
        """
        secret = self.jwt_secret.get_secret_value()
        if self.env not in DEVELOPMENT_ENVS and secret.lower().startswith("change-me"):
            raise ValueError(
                "COGES_JWT_SECRET garde sa valeur de modèle : tirez-en une "
                f"(openssl rand -hex 32) — COGES_ENV vaut « {self.env} »."
            )
        return self

    @model_validator(mode="after")
    def _frozen_clock_only_in_local_and_ci(self) -> "Settings":
        """Refuse au démarrage une heure figée hors `local` et `ci` (ADR 0065)."""
        if self.frozen_now is not None and self.env not in DEVELOPMENT_ENVS:
            raise ValueError(
                "COGES_FROZEN_NOW n'est accepté qu'en local et en CI "
                f"(COGES_ENV vaut « {self.env} »)."
            )
        return self

    @field_validator("access_team_domain", "access_aud", "access_certs_url", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: Any) -> Any:
        """Le compose transmet une chaîne vide quand rien n'est configuré."""
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _access_is_complete(self) -> "Settings":
        """Refuse au démarrage une configuration Access à moitié posée (ADR 0104)."""
        if (self.access_team_domain is None) != (self.access_aud is None):
            raise ValueError(
                "COGES_ACCESS_TEAM_DOMAIN et COGES_ACCESS_AUD vont ensemble : posez les deux, "
                "ou aucun."
            )
        if self.access_team_domain is not None and not ACCESS_TEAM_DOMAIN.fullmatch(
            self.access_team_domain
        ):
            raise ValueError(
                "COGES_ACCESS_TEAM_DOMAIN est un nom d'hôte nu : <équipe>.cloudflareaccess.com."
            )
        if self.access_aud is not None and not ACCESS_AUD.fullmatch(self.access_aud):
            raise ValueError("COGES_ACCESS_AUD compte 64 caractères hexadécimaux.")
        if self.access_certs_url is not None and self.env not in DEVELOPMENT_ENVS:
            raise ValueError(
                "COGES_ACCESS_CERTS_URL n'est accepté qu'en local et en CI "
                f"(COGES_ENV vaut « {self.env} »)."
            )
        return self

    @field_validator("vapid_public_key", "vapid_private_key", "vapid_subject", mode="before")
    @classmethod
    def _empty_vapid_is_unset(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _vapid_is_complete(self) -> "Settings":
        """Refuse au démarrage des clés VAPID à moitié posées ou fausses (ADR 0120)."""
        values = (self.vapid_public_key, self.vapid_private_key, self.vapid_subject)
        if all(value is None for value in values):
            return self
        if any(value is None for value in values):
            raise ValueError(
                "COGES_VAPID_PUBLIC_KEY, COGES_VAPID_PRIVATE_KEY et COGES_VAPID_SUBJECT vont "
                "ensemble : posez les trois, ou aucune."
            )
        assert self.vapid_public_key and self.vapid_private_key and self.vapid_subject
        problem = vapid_problem(
            self.vapid_public_key,
            self.vapid_private_key.get_secret_value(),
            self.vapid_subject,
        )
        if problem is not None:
            raise ValueError(problem)
        return self

    @field_validator(
        "cloudinary_cloud_name", "cloudinary_api_key", "cloudinary_api_secret", mode="before"
    )
    @classmethod
    def _empty_cloudinary_is_unset(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _cloudinary_is_complete(self) -> "Settings":
        """Refuse au démarrage un compte Cloudinary à moitié posé (ADR 0121)."""
        values = (self.cloudinary_cloud_name, self.cloudinary_api_key, self.cloudinary_api_secret)
        if any(value is None for value in values) and not all(value is None for value in values):
            raise ValueError(
                "COGES_CLOUDINARY_CLOUD_NAME, COGES_CLOUDINARY_API_KEY et "
                "COGES_CLOUDINARY_API_SECRET vont ensemble : posez les trois, ou aucune."
            )
        if (
            self.cloudinary_api_base != "https://api.cloudinary.com"
            and self.env not in DEVELOPMENT_ENVS
        ):
            raise ValueError(
                "COGES_CLOUDINARY_API_BASE n'est accepté qu'en local et en CI "
                f"(COGES_ENV vaut « {self.env} »)."
            )
        return self

    @property
    def photos_enabled(self) -> bool:
        """Les photos des articles sont configurées (ADR 0121)."""
        return self.cloudinary_api_secret is not None

    @property
    def push_enabled(self) -> bool:
        """Les notifications sur le téléphone sont configurées."""
        return self.vapid_private_key is not None

    @field_validator("signup_ip_hash_key", mode="before")
    @classmethod
    def _empty_signup_key_is_unset(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("signup_ip_hash_key")
    @classmethod
    def _signup_key_is_long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < 32:
            raise ValueError("COGES_SIGNUP_IP_HASH_KEY : 32 caractères au moins.")
        return value

    def require_signup_ip_hash_key(self) -> bytes:
        """Clé du HMAC des demandes ; refus hors `local` et `ci` quand elle manque."""
        if self.signup_ip_hash_key is not None:
            return self.signup_ip_hash_key.get_secret_value().encode()
        if self.env not in DEVELOPMENT_ENVS:
            raise RuntimeError(
                "COGES_SIGNUP_IP_HASH_KEY manque : l'inscription libre-service en a besoin "
                f"(COGES_ENV vaut « {self.env} »)."
            )
        return b"coges-signup-cle-de-developpement-seulement"

    @field_validator("mfa_encryption_key", mode="before")
    @classmethod
    def _empty_key_is_unset(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("mfa_encryption_key")
    @classmethod
    def _mfa_key_is_32_bytes(cls, value: SecretStr | None) -> SecretStr | None:
        """Refuse au démarrage une clé qui ne fait pas 32 octets en base64url."""
        if value is not None and decode_mfa_key(value.get_secret_value()) is None:
            raise ValueError(
                "COGES_MFA_ENCRYPTION_KEY : 32 octets aléatoires en base64url "
                "(openssl rand -base64 32 | tr '+/' '-_')."
            )
        return value

    def require_mfa_encryption_key(self) -> bytes:
        """Clé maîtresse de la double authentification ; refus hors `local` et `ci`
        quand elle manque (le défaut de développement est public)."""
        if self.mfa_encryption_key is not None:
            key = decode_mfa_key(self.mfa_encryption_key.get_secret_value())
            assert key is not None  # vérifiée au chargement
            return key
        if self.env not in DEVELOPMENT_ENVS:
            raise RuntimeError(
                "COGES_MFA_ENCRYPTION_KEY manque : l'administration exige la double "
                f"authentification (COGES_ENV vaut « {self.env} »)."
            )
        return DEVELOPMENT_MFA_KEY

    @property
    def cors_origin_list(self) -> list[str]:
        """Origines CORS, sans espaces ni entrées vides."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def require_app_url(self) -> str:
        """DSN de `coges_app`, ou une erreur explicite si le processus ne l'a pas reçu."""
        if not self.database_url_app:
            raise RuntimeError(
                "COGES_DATABASE_URL_APP est absent : ce processus ne peut pas ouvrir de "
                "transaction applicative."
            )
        return self.database_url_app

    def require_owner_url(self) -> str:
        """DSN propriétaire, ou une erreur explicite si le processus n'a pas le droit de migrer."""
        if not self.database_url_owner:
            raise RuntimeError(
                "COGES_DATABASE_URL_OWNER est absent : ce processus ne peut pas migrer la base."
            )
        return self.database_url_owner

    def require_relay_url(self) -> str:
        """DSN du relais, ou une erreur explicite : jamais de repli sur `coges_app`.

        Se rabattre silencieusement sur le rôle applicatif ferait échouer le relais
        sur la RLS, un lot à la fois, sans que la cause soit lisible.
        """
        if not self.database_url_relay:
            raise RuntimeError(
                "COGES_DATABASE_URL_RELAY est absent : ce processus ne peut pas relayer l'outbox."
            )
        return self.database_url_relay

    def require_analytics_url(self) -> str:
        """DSN du rôle analytique, ou une erreur explicite.

        `coges_app` n'a pas le droit DELETE : sans ce DSN, la purge des faits devenus
        vides échouerait au lieu de laisser un agrégat faussement complet.
        """
        if not self.database_url_analytics:
            raise RuntimeError(
                "COGES_DATABASE_URL_ANALYTICS est absent : ce processus ne peut pas "
                "reconstruire les agrégats."
            )
        return self.database_url_analytics

    def require_platform_url(self) -> str:
        """DSN de l'administration, ou une erreur explicite : jamais de repli sur `coges_app`.

        Se rabattre sur le rôle applicatif ne montrerait aucune entreprise (la RLS) ; ce
        serait surtout ouvrir à l'administration un rôle qui lit les ventes.
        """
        if not self.database_url_platform:
            raise RuntimeError(
                "COGES_DATABASE_URL_PLATFORM est absent : ce processus ne peut pas servir "
                "l'administration de la plateforme."
            )
        return self.database_url_platform

    def refuse_cli_url_in_the_api(self) -> None:
        """L'API déployée ne porte jamais l'adresse qui peut effacer une boutique (ADR 0154)."""
        if self.database_url_cli and self.env not in ("local", "ci"):
            raise RuntimeError(
                "COGES_DATABASE_URL_CLI ne doit pas exister dans l'API : sa place est dans le "
                "seul conteneur worker."
            )

    def require_cli_url(self) -> str:
        """DSN de l'effacement d'une boutique, ou une erreur explicite : jamais de repli."""
        if not self.database_url_cli:
            raise MissingCliUrlError(
                "COGES_DATABASE_URL_CLI est absent : cette commande se lance dans le conteneur "
                "worker (docs/runbooks/effacement-boutique.md)."
            )
        return self.database_url_cli


@lru_cache
def get_settings() -> Settings:
    """Instance unique, mise en cache pour tout le processus."""
    return Settings()
