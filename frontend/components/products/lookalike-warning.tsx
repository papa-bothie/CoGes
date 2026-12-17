"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import type { Schemas } from "@/lib/api/schema";
import { labels } from "@/lib/labels";
import { qtyWithUnit } from "@/lib/units";

type Lookalike = Schemas["LookalikeProduct"];

const t = labels.products.newForm.lookalike;

function figures(item: Lookalike): string {
  if (!item.is_stock_tracked) return t.untracked;
  const at = (kind: string) =>
    item.locations?.find((place) => place.kind === kind)?.qty_on_hand ?? "0";
  // Avec un dépôt : les deux lieux ; sans : le stock tout court.
  if (item.locations?.some((place) => place.kind === "reserve")) {
    return t.figures(qtyWithUnit(at("store"), item.unit), qtyWithUnit(at("reserve"), item.unit));
  }
  return t.stock(qtyWithUnit(item.qty_on_hand, item.unit));
}

/**
 * « Cet article existe déjà » (prompt 49 F3, ADR 0149), montré **avant** d'enregistrer :
 * même code-barres, ou même nom sans majuscules, accents ni espaces. « Ajouter du stock »
 * ouvre la livraison avec l'article sur la liste ; « Créer quand même » garde un vrai
 * article différent. Un code-barres déjà pris ne se crée pas (le serveur le refuse).
 */
export function LookalikeWarning({
  items,
  creating,
  onCreateAnyway,
}: {
  items: readonly Lookalike[];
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
              <Link href={`/inventory/receive?product=${item.product_id}`}>{t.addStock}</Link>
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
