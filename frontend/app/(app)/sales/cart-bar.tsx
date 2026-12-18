"use client";

import { ShoppingBasket } from "lucide-react";
import { useEffect, useState, type RefObject } from "react";

import { labels } from "@/lib/labels";

const t = labels.sales.editor;

/**
 * Barre du panier sur téléphone (prompt 50, bloc P, ADR 0150) : « 3 articles · 12 500 F ·
 * Voir le panier », posée au-dessus de la barre basse, sous 768 px seulement, dès le premier
 * article. Elle disparaît quand le panier est à l'écran : elle ne cache jamais le bouton
 * « Encaisser ». Le total est celui du serveur, comme le reste du panier (ADR 0052).
 *
 * Région « Panier » sans `aria-live` : un lecteur d'écran la trouve, mais le total n'est pas
 * relu à chaque changement (le panier, lui, annonce son total).
 */
export function CartBar({
  count,
  total,
  cart,
}: {
  count: number;
  total: string;
  cart: RefObject<HTMLElement | null>;
}) {
  const cartInView = useInView(cart);
  if (count === 0) return null;
  return (
    <>
      {/* La place de la barre au bas de la page : la grille ne passe jamais dessous. */}
      <div aria-hidden className="h-20 md:hidden" />
      <div
        role="region"
        aria-label={t.cart}
        hidden={cartInView}
        className="fixed inset-x-0 bottom-[calc(76px+env(safe-area-inset-bottom))] z-30 px-3 pb-2 md:hidden"
      >
        <button
          type="button"
          onClick={() => {
            const element = cart.current;
            if (!element) return;
            element.scrollIntoView({ behavior: "smooth", block: "start" });
            element.focus({ preventScroll: true });
          }}
          className="flex min-h-14 w-full items-center gap-3 rounded-carte bg-ventes px-4 text-left font-bold text-primary-foreground shadow-lg outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          <ShoppingBasket className="size-6 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1 truncate numeric">{t.cartBar(count, total)}</span>
          <span className="shrink-0 underline underline-offset-4">{t.seeCart}</span>
        </button>
      </div>
    </>
  );
}

/** Vrai tant qu'une partie de l'élément est à l'écran (sans observateur : faux). */
function useInView(target: RefObject<HTMLElement | null>): boolean {
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const element = target.current;
    if (!element || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) =>
      setInView(Boolean(entry?.isIntersecting)),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [target]);
  return inView;
}
