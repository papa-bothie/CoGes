"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import type { Schemas } from "@/lib/api/schema";
import { compareDecimal } from "@/lib/decimal";
import { labels } from "@/lib/labels";
import type { Place } from "@/lib/locations";
import { qtyWithUnit } from "@/lib/units";

type Lookalike = Schemas["LookalikeProduct"];

const t = labels.products.newForm.lookalike;

function figures(item: Lookalike): string {
  if (!item.is_stock_tracked) return t.untracked;
  const at = (kind: string) =>
    item.locations?.find((place) => place.kind === kind)?.qty_on_hand ?? "0";
  // Avec un dépôt : les deux lieux, le dépôt seulement s'il en garde ; sans : le stock.
  if (!item.locations?.some((place) => place.kind === "reserve")) {
    return t.stock(qtyWithUnit(item.qty_on_hand, item.unit));
  }
  const store = qtyWithUnit(at("store"), item.unit);
  if (compareDecimal(at("reserve"), "0") !== 1) return t.storeOnly(store);
  return t.figures(store, qtyWithUnit(at("reserve"), item.unit));
}

/**
 * La livraison de cet article, avec ce que la personne avait déjà saisi : la quantité de
 * départ et le lieu choisi (rien n'est à retaper).
 */
export function addStockHref(productId: string, qty: string | null, place: Place | null): string {
  const query = new URLSearchParams({ product: productId });
  if (qty) query.set("qty", qty);
  if (place) query.set("place", place);
  return `/inventory/receive?${query.toString()}`;
}

/**
 * « Cet article existe déjà » (prompt 49 F3, ADR 0149), montré **avant** d'enregistrer :
 * même code-barres, ou même nom sans majuscules, accents ni espaces. « Ajouter du stock »
 * ouvre la livraison avec l'article, la quantité et le lieu déjà saisis ; « Créer quand
 * même » garde un vrai article différent. Un code-barres déjà pris ne se crée pas (le serveur le refuse).
 */
export function LookalikeWarning({
  items,
  qty = null,
  place = null,
  creating,
  onCreateAnyway,
}: {
  items: readonly Lookalike[];
  /** Quantité de départ saisie dans « Nouvel article », reprise par la livraison. */
  qty?: string | null;
  /** Lieu choisi dans « Où ranger ce stock ? », repris par la livraison. */
  place?: Place | null;
  creating: boolean;
  onCreateAnyway: () => void;
}) {
  const codeTaken = items.some((item) => item.same_barcode);
  const box = useRef<HTMLElement>(null);
  // Sur un téléphone, l'alerte naît sous le bas de l'écran : elle vient sous les yeux.
  useEffect(() => {
    box.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [items]);
  return (
    <section
      ref={box}
      role="alert"
      aria-labelledby="lookalike-title"
      className="flex scroll-mt-20 flex-col gap-4 rounded-carte border-2 border-stock bg-stock-teinte p-4"
    >
      <h2
        id="lookalike-title"
        className="flex items-center gap-2 text-titre-carte text-stock-encre"
      >
        <TriangleAlert className="size-6 shrink-0" aria-hidden />
        {items.length > 1 ? t.titleMany : t.title}
      </h2>
      <ul className="flex flex-col gap-3">
        {items.map((item) => (
          <li key={item.product_id} className="flex flex-col gap-2 rounded-champ bg-card p-3.5">
            <span className="text-lg font-bold">
              {item.name}
              {item.same_barcode && (
                <span className="ml-2 rounded-full bg-stock px-2.5 py-0.5 text-petit font-bold text-primary-foreground">
                  {t.sameCode}
                </span>
              )}
            </span>
            {item.description && (
              <span className="text-petit text-muted-foreground">{item.description}</span>
            )}
            <span className="text-encre-2">{figures(item)}</span>
            <Button
              asChild
              variant="stock"
              size="standard"
              className="h-auto min-h-cible w-full justify-center py-2 text-center whitespace-normal sm:w-auto sm:self-start"
            >
              <Link href={addStockHref(item.product_id, qty, place)}>{t.addStock}</Link>
            </Button>
          </li>
        ))}
      </ul>
      {codeTaken ? (
        <p className="text-encre-2">{t.codeTaken}</p>
      ) : (
        <Button
          type="button"
          variant="secondaire"
          size="standard"
          className="self-start"
          disabled={creating}
          onClick={onCreateAnyway}
        >
          {t.createAnyway}
        </Button>
      )}
    </section>
  );
}
