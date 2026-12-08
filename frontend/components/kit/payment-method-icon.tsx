import { Smartphone, Undo2, Wallet, type LucideIcon } from "lucide-react";
import Image from "next/image";

import { labels } from "@/lib/labels";
import { cn } from "@/lib/utils";

/** Un moyen de paiement tel que l'API le rend (le retour déduit compris). */
export type MethodCode = keyof typeof labels.paymentMethods;

/**
 * Les six images déposées par le propriétaire dans `public/payment/`, utilisées telles
 * quelles (prompt 47, bloc I ; ADR 0145) : PNG de 1 à 10 Ko, aucun SVG.
 */
export const METHOD_IMAGES: Partial<Record<MethodCode, string>> = {
  cash: "/payment/especes.png",
  wave: "/payment/wave.png",
  orange_money: "/payment/orange-money.png",
  bank_transfer: "/payment/virement.png",
  card: "/payment/carte.png",
  cheque: "/payment/cheque.png",
};

/** Sans fichier : une icône générique de lucide (téléphone pour le mobile money). */
const FALLBACK: Partial<Record<MethodCode, LucideIcon>> = {
  mobile_money: Smartphone,
  offset: Undo2,
};

export function methodName(method: string): string {
  return labels.paymentMethods[method as MethodCode] ?? method;
}

/**
 * L'image d'un moyen dans un cadre commun (bord, coins, fond de carte), décorative : le nom
 * l'accompagne toujours, à l'écran ou pour le lecteur d'écran (`PaymentMethodLabel`).
 */
export function PaymentMethodIcon({
  method,
  size = 24,
  className,
}: {
  method: string;
  /** Côté du cadre, en pixels. */
  size?: number;
  className?: string;
}) {
  const src = METHOD_IMAGES[method as MethodCode];
  const Icon = FALLBACK[method as MethodCode] ?? Wallet;
  return (
    <span
      aria-hidden
      data-method-icon={method}
      data-fallback={src ? undefined : "true"}
      style={{ width: size, height: size }}
      className={cn(
        "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-[6px] border border-border bg-card text-muted-foreground",
        className,
      )}
    >
      {src ? (
        <Image
          src={src}
          alt=""
          width={size}
          height={size}
          unoptimized
          className="size-full object-contain p-px"
        />
      ) : (
        <Icon className="size-[70%]" strokeWidth={2} />
      )}
    </span>
  );
}

/**
 * L'icône et le nom du moyen. `compact` : le nom n'est plus écrit à côté, il reste lu par
 * le lecteur d'écran et montré en infobulle (`title`).
 */
export function PaymentMethodLabel({
  method,
  size = 22,
  compact = false,
  className,
  name,
}: {
  method: string;
  size?: number;
  compact?: boolean;
  className?: string;
  /** Le nom à dire, s'il diffère du nom du moyen (« Wave (annulé) »). */
  name?: string;
}) {
  const text = name ?? methodName(method);
  return (
    <span
      className={cn("inline-flex items-center gap-1.5 align-middle", className)}
      title={compact ? text : undefined}
    >
      <PaymentMethodIcon method={method} size={size} />
      <span className={compact ? "sr-only" : undefined}>{text}</span>
    </span>
  );
}
