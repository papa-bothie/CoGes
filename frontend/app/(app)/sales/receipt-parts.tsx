"use client";

import { Mail, MapPin, Phone } from "lucide-react";
import Image from "next/image";
import type { ReactNode } from "react";

import { useCompanyLogo } from "@/hooks/use-company-logo";
import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

type Company = Schemas["ReceiptCompany"];
const t = labels.receipt;

/**
 * Pièces communes du ticket, de la facture et du bon de retour (prompt 35, bloc F, ADR 0112).
 *
 * Palette d'impression : uniquement les jetons `recu-*` (encre, gris, filet, en-tête,
 * papier), lisibles en noir et blanc ; aucune couleur de rubrique sur une pièce imprimée.
 */

/** Ligne gauche / droite d'un ticket ; le montant reste à droite, en chiffres tabulaires. */
export function ReceiptRow({
  left,
  right,
  className,
}: {
  left: ReactNode;
  right: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex justify-between gap-2", className)}>
      <span className="min-w-0">{left}</span>
      <span className="shrink-0 text-right numeric">{right}</span>
    </div>
  );
}

/** Le logo de la boutique, s'il y en a un ; `monochrome` pour le petit ticket thermique. */
export function ShopLogo({
  company,
  className,
  monochrome = false,
}: {
  company: Company;
  className?: string;
  monochrome?: boolean;
}) {
  const url = useCompanyLogo(company.logo_updated_at);
  if (!url) return null;
  return (
    // eslint-disable-next-line @next/next/no-img-element -- adresse data: locale (ADR 0111)
    <img
      src={url}
      alt={t.logoAlt(company.name)}
      className={cn("object-contain", monochrome && "grayscale", className)}
    />
  );
}

/** En-tête centré du petit ticket et du bon de retour : logo, nom, adresse, téléphone. */
export function TicketHeader({
  company,
  largeLogo = false,
}: {
  company: Company;
  /** Ticket de vente (ADR 0151) : 60 % de la largeur, 25 mm de haut au plus. Le bon de
   * retour et le reçu de règlement gardent le petit logo. */
  largeLogo?: boolean;
}) {
  return (
    <div className="flex flex-col items-center text-center">
      <ShopLogo
        company={company}
        monochrome
        className={largeLogo ? "mb-2 max-h-[25mm] max-w-[60%]" : "mb-1.5 max-h-14 max-w-[160px]"}
      />
      <div className="text-base font-bold uppercase">{company.name}</div>
      {company.address && <div className="font-bold">{company.address}</div>}
      {company.phone && <div>{t.phone(company.phone)}</div>}
    </div>
  );
}

/** Tampon penché d'une pièce annulée (« VENTE ANNULÉE », « REÇU ANNULÉ »…). */
export function CancelledStamp({ text, big = false }: { text: string; big?: boolean }) {
  return (
    <div
      aria-hidden
      className={cn(
        "absolute left-1/2 -translate-x-1/2 -translate-y-1/2 -rotate-[18deg] border-recu-encre bg-recu-papier/85 tracking-[0.08em] text-recu-encre",
        big
          ? "top-[40%] border-4 px-6 py-2 text-[44px] font-extrabold"
          : "top-[45%] border-3 px-3.5 py-1.5 text-[22px] font-bold",
      )}
    >
      {text}
    </div>
  );
}

function logoInitials(name: string): string {
  return name
    .trim()
    .split(/\s+/)
    .slice(-2)
    .map((word) => word.charAt(0).toLocaleUpperCase("fr-FR"))
    .join("");
}

/** Pastille ronde claire cerclée de filet, icône d'accent, devant une coordonnée de
 * l'en-tête (modèle de facture ; lot A, ADR 0130). */
function Pastille({ icon: Icon }: { icon: typeof Phone }) {
  return (
    <span
      aria-hidden
      data-pastille
      className="flex size-7 shrink-0 items-center justify-center rounded-full border border-facture-filet bg-facture-accent-clair text-facture-accent"
    >
      <Icon className="size-4" />
    </span>
  );
}

/**
 * En-tête des pièces A4 (facture, reçu de règlement, pièce de paiement ; modèle de
 * facture, ADR 0112 et 0130) : logo ou initiales, nom de la boutique, coordonnées à
 * pastilles, filet vert.
 */
export function A4ShopHeader({ company }: { company: Company }) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-6 border-b-2 border-facture-filet pb-4">
      <div className="flex min-w-0 items-center gap-3.5">
        <ShopLogo company={company} className="max-h-16 max-w-44 shrink-0" />
        {!company.logo_updated_at && (
          <div
            aria-hidden
            className="flex size-14 shrink-0 items-center justify-center rounded-full border-2 border-facture-filet bg-facture-accent-clair text-xl font-extrabold text-facture-accent"
          >
            {logoInitials(company.name)}
          </div>
        )}
        <div className="text-xl font-extrabold text-facture-accent">{company.name}</div>
      </div>
      {(company.phone || company.address || company.email) && (
        <ul aria-label={t.contacts} className="flex flex-wrap gap-x-7 gap-y-2 text-[14px]">
          {company.phone && (
            <li className="flex items-center gap-2">
              <Pastille icon={Phone} />
              {company.phone}
            </li>
          )}
          {company.address && (
            <li className="flex max-w-64 items-center gap-2">
              <Pastille icon={MapPin} />
              {company.address}
            </li>
          )}
          {company.email && (
            <li className="flex items-center gap-2 break-all">
              <Pastille icon={Mail} />
              {company.email}
            </li>
          )}
        </ul>
      )}
    </header>
  );
}

/** « Facture éditée avec CoGes » au pied d'une pièce A4, avec le logotype. */
export function A4MadeWith({ text }: { text: string }) {
  return (
    <div className="mt-2.5 flex items-center gap-1.5 text-xs text-recu-gris">
      {text}
      <Image
        src="/brand/coges-wordmark.png"
        alt="CoGes"
        width={51}
        height={12}
        unoptimized
        style={{ width: 51, height: 12 }}
      />
    </div>
  );
}
