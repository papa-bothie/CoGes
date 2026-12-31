"use client";

import { FileDown, X } from "lucide-react";
import { useId, useState } from "react";

import { Chip } from "@/components/kit/chip";
import { SearchList } from "@/components/kit/search-list";
import { secondaryActionClasses } from "@/components/kit/secondary-action";
import { PdfExport, type PurchaseChoice } from "@/components/pdf-export";
import { PeriodChoice, usePeriodChoice } from "@/components/period-choice";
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
import { api, unwrap } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";

const t = labels.purchasesExport;
const PLACES = [undefined, "store", "reserve"] as const;
const STATUSES = [undefined, "due", "partial", "paid"] as const;

type SupplierRef = { id: string; name: string };

/**
 * « Exporter les achats » (prompt 54, bloc A, ADR 0161) : un bouton, puis une fenêtre où
 * l'on choisit la période, les fournisseurs, le lieu de réception et ce qui est payé ; en
 * PDF ou en Excel. Rien sans les droits (voir les dettes et exporter), que le serveur
 * revérifie ; les prix d'achat n'y sont que pour qui les voit.
 */
export function PurchasesExport({
  supplier,
  className = secondaryActionClasses,
  iconClassName = "size-5",
}: {
  /** Un fournisseur imposé (sa fiche) : pas de choix. */
  supplier?: SupplierRef;
  className?: string;
  iconClassName?: string;
}) {
  const allowed = usePermission(PDF_EXPORTS.purchases);
  if (!allowed) return null;
  return (
    <Dialog>
      <DialogTrigger className={className}>
        <FileDown className={iconClassName} aria-hidden />
        {supplier ? t.buttonOne : t.button}
      </DialogTrigger>
      <DialogContent className="max-h-[92dvh] grid-cols-[minmax(0,1fr)] gap-5 overflow-y-auto p-5 text-corps sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="pr-8 text-titre-carte">
            {supplier ? t.titleOne(supplier.name) : t.title}
          </DialogTitle>
          <DialogDescription className="text-encre-2">{t.hint}</DialogDescription>
        </DialogHeader>
        <Choices supplier={supplier} />
      </DialogContent>
    </Dialog>
  );
}

/** Remonté à chaque ouverture : la fenêtre repart de « ce mois, tous les achats ». */
function Choices({ supplier }: { supplier?: SupplierRef }) {
  const places = useStockPlaces();
  const canSeeCosts = usePermission("costs:read");
  const canPickSuppliers = usePermission("suppliers:read");
  const time = usePeriodChoice();
  const [suppliers, setSuppliers] = useState<SupplierRef[] | null>(null);
  const [place, setPlace] = useState<(typeof PLACES)[number]>();
  const [status, setStatus] = useState<(typeof STATUSES)[number]>();

  const chosen = supplier ? [supplier] : suppliers;
  const missing = chosen !== null && chosen.length === 0;
  const choice: PurchaseChoice = {
    ...(chosen?.length ? { supplier_id: chosen.map((item) => item.id) } : {}),
    ...(places.hasReserve && place ? { location: place } : {}),
    ...(status ? { status } : {}),
  };
  const { period } = time;
  const disabled = missing || period === null;

  return (
    <>
      <PeriodChoice state={time} rubrique="argent" />
      {!supplier && canPickSuppliers && <SupplierScope value={suppliers} onChange={setSuppliers} />}
      {places.hasReserve && (
        <Group label={t.where}>
          {PLACES.map((value) => (
            <Pick key={value ?? "all"} selected={place === value} onClick={() => setPlace(value)}>
              {labels.pdfExport.places[value ?? "all"]}
            </Pick>
          ))}
        </Group>
      )}
      <Group label={t.which}>
        {STATUSES.map((value) => (
          <Pick key={value ?? "all"} selected={status === value} onClick={() => setStatus(value)}>
            {t.statuses[value ?? "all"]}
          </Pick>
        ))}
      </Group>
      {!canSeeCosts && <p className="text-encre-2">{t.withoutPrices}</p>}

      <div className="flex flex-col gap-2.5 border-t border-filet pt-4">
        {missing && <p className="text-encre-2">{t.noSupplier}</p>}
        <div className="flex flex-wrap items-start gap-2.5">
          <PdfExport
            // Un autre choix est un autre document : ni message ni clé d'avant.
            key={JSON.stringify([choice, period])}
            kind="purchases"
            purchases={choice}
            period={period ?? { from: "", to: "" }}
            disabled={disabled}
          />
          <DownloadButton
            disabled={disabled}
            download={async () =>
              saveResponse(
                await api.GET("/api/v1/analytics/purchases/xlsx", {
                  parseAs: "blob",
                  params: { query: { ...period!, ...choice } },
                }),
                "achats.xlsx",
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

function Group({ label, children }: { label: string; children: React.ReactNode }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-2.5">
      <p id={id} className="text-libelle">
        {label}
      </p>
      <div role="group" aria-labelledby={id} className="flex flex-wrap gap-2.5">
        {children}
      </div>
    </div>
  );
}

function Pick({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Chip rubrique="argent" selected={selected} aria-pressed={selected} onClick={onClick}>
      {children}
    </Chip>
  );
}

/** « Tous » ou des fournisseurs cherchés un à un sur le serveur. */
function SupplierScope({
  value,
  onChange,
}: {
  value: SupplierRef[] | null;
  onChange: (next: SupplierRef[] | null) => void;
}) {
  const picked = value ?? [];
  return (
    <div className="flex min-w-0 flex-col gap-2.5">
      <Group label={t.who}>
        <Pick selected={value === null} onClick={() => onChange(null)}>
          {t.everyone}
        </Pick>
        <Pick selected={value !== null} onClick={() => onChange(picked)}>
          {t.some}
        </Pick>
      </Group>
      {value !== null && (
        <>
          {picked.length > 0 && (
            <ul className="flex flex-wrap gap-2">
              {picked.map((item) => (
                <li key={item.id}>
                  <Chip
                    rubrique="argent"
                    selected
                    aria-label={t.remove(item.name)}
                    onClick={() => onChange(picked.filter((other) => other.id !== item.id))}
                  >
                    {item.name}
                    <X className="size-4" aria-hidden />
                  </Chip>
                </li>
              ))}
            </ul>
          )}
          <SearchList
            inline
            rubrique="argent"
            label={t.pick}
            queryKey={queryKeys.suppliers.list({ purchases: true })}
            search={async (text) =>
              (
                await unwrap(
                  api.GET("/api/v1/suppliers", {
                    params: { query: { search: text || undefined, page_size: 50 } },
                  }),
                )
              ).items
            }
            itemKey={(item) => item.id}
            renderItem={(item) => item.name}
            onSelect={(item) => {
              if (!picked.some((other) => other.id === item.id)) {
                onChange([...picked, { id: item.id, name: item.name }]);
              }
            }}
          />
        </>
      )}
    </div>
  );
}
