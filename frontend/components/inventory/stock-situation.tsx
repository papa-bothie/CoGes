"use client";

import { Printer } from "lucide-react";
import { useId, useState } from "react";

import { CategoryScope } from "@/components/inventory/category-scope";
import { Chip } from "@/components/kit/chip";
import { secondaryActionClasses } from "@/components/kit/secondary-action";
import { PdfExport, type StockChoice, type StockPlace } from "@/components/pdf-export";
import { DownloadButton, saveResponse } from "@/components/spreadsheet-export";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { usePermission } from "@/hooks/use-permission";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { PDF_EXPORTS } from "@/lib/access";
import { api } from "@/lib/api/client";
import { labels } from "@/lib/labels";

const t = labels.stockSituation;
const PLACES: readonly StockPlace[] = ["all", "store", "reserve"];

/**
 * « Imprimer la situation du stock » (prompt 54, bloc S, ADR 0160) : un bouton, puis une
 * fenêtre où l'on choisit le lieu, les catégories, les articles et, pour qui voit les prix
 * d'achat, avec ou sans les valeurs ; en PDF ou en Excel. Rien sans les droits (voir le
 * stock et exporter), que le serveur revérifie.
 */
export function StockSituation({
  place,
  className = secondaryActionClasses,
  iconClassName = "size-5",
}: {
  /** Un lieu imposé (la page Dépôt) : pas de choix. */
  place?: StockPlace;
  className?: string;
  iconClassName?: string;
}) {
  const allowed = usePermission(PDF_EXPORTS.stock);
  if (!allowed) return null;
  return (
    <Dialog>
      <DialogTrigger className={className}>
        <Printer className={iconClassName} aria-hidden />
        {t.button}
      </DialogTrigger>
      <DialogContent className="max-h-[92dvh] grid-cols-[minmax(0,1fr)] gap-5 overflow-y-auto p-5 text-corps sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="pr-8 text-titre-carte">{t.title}</DialogTitle>
          <DialogDescription className="text-encre-2">{t.hint}</DialogDescription>
        </DialogHeader>
        <Choices place={place} />
      </DialogContent>
    </Dialog>
  );
}

/** Remonté à chaque ouverture : la fenêtre repart de « tout le stock ». */
function Choices({ place }: { place?: StockPlace }) {
  const id = useId();
  const places = useStockPlaces();
  const canSeeCosts = usePermission("costs:read");
  const canSeeTotal = usePermission("analytics:read");
  const [chosenPlace, setPlace] = useState<StockPlace>("all");
  const [categories, setCategories] = useState<string[] | null>(null);
  const [inStock, setInStock] = useState(false);
  const [watch, setWatch] = useState(false);
  const [withValues, setWithValues] = useState(true);

  const location = place ?? (places.hasReserve ? chosenPlace : undefined);
  // Le dépôt ne liste que ce qu'il contient, sans seuil : ces deux choix n'y disent rien.
  const byState = location !== "reserve";
  const missing = categories !== null && categories.length === 0;
  const choice: StockChoice = {
    ...(location ? { location } : {}),
    ...(categories?.length ? { category_id: categories } : {}),
    ...(byState && inStock ? { in_stock: true } : {}),
    ...(byState && watch ? { watch: true } : {}),
    ...(canSeeCosts && !withValues ? { values: false } : {}),
  };
  const narrowed = Boolean(choice.category_id || choice.in_stock || choice.watch);

  return (
    <>
      {place === undefined && places.hasReserve && (
        <div className="flex flex-col gap-2.5">
          <p id={`${id}-place`} className="text-libelle">
            {t.where}
          </p>
          <div role="group" aria-labelledby={`${id}-place`} className="flex flex-wrap gap-2.5">
            {PLACES.map((value) => (
              <Chip
                key={value}
                rubrique="stock"
                selected={chosenPlace === value}
                aria-pressed={chosenPlace === value}
                onClick={() => setPlace(value)}
              >
                {labels.pdfExport.places[value]}
              </Chip>
            ))}
          </div>
        </div>
      )}

      <CategoryScope label={t.what} value={categories} onChange={setCategories} />

      {byState && (
        <div className="flex flex-col gap-1">
          <Check label={t.inStock} checked={inStock} onChange={setInStock} />
          <Check label={t.watch} hint={t.watchHint} checked={watch} onChange={setWatch} />
        </div>
      )}

      {canSeeCosts ? (
        <div className="flex flex-col gap-2.5">
          <p id={`${id}-values`} className="text-libelle">
            {t.values}
          </p>
          <div role="group" aria-labelledby={`${id}-values`} className="flex flex-wrap gap-2.5">
            {([true, false] as const).map((value) => (
              <Chip
                key={String(value)}
                rubrique="stock"
                selected={withValues === value}
                aria-pressed={withValues === value}
                onClick={() => setWithValues(value)}
              >
                {value ? t.withValues : t.withoutValues}
              </Chip>
            ))}
          </div>
        </div>
      ) : (
        canSeeTotal && narrowed && <p className="text-encre-2">{t.totalOnlyWhole}</p>
      )}

      <div className="flex flex-col gap-2.5 border-t border-filet pt-4">
        {missing && <p className="text-encre-2">{labels.stockCount.form.noCategory}</p>}
        <div className="flex flex-wrap items-start gap-2.5">
          <PdfExport
            // Un autre choix est un autre document : ni message ni clé d'avant.
            key={JSON.stringify(choice)}
            kind="stock"
            rubrique="stock"
            stock={choice}
            disabled={missing}
          />
          <DownloadButton
            disabled={missing}
            download={async () =>
              saveResponse(
                await api.GET("/api/v1/analytics/stock/xlsx", {
                  parseAs: "blob",
                  params: { query: choice },
                }),
                "stock.xlsx",
              )
            }
          >
            {labels.pdfExport.excel}
          </DownloadButton>
        </div>
      </div>
    </>
  );
}

function Check({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  const id = useId();
  return (
    <label className="flex min-h-12 items-start gap-3 py-2">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        aria-describedby={hint ? id : undefined}
        className="mt-0.5 size-6 shrink-0 accent-stock"
      />
      <span>
        <span className="block text-libelle">{label}</span>
        {hint && (
          <span id={id} className="block text-encre-2">
            {hint}
          </span>
        )}
      </span>
    </label>
  );
}
