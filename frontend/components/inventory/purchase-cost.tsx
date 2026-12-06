"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { toast } from "sonner";

import { BackLink } from "@/components/back-link";
import { ErrorState } from "@/components/error-state";
import { FieldError } from "@/components/field-error";
import { cleanAmount } from "@/components/kit/amount-field";
import { fieldClasses } from "@/components/kit/rubrique";
import { Skeleton } from "@/components/ui/skeleton";
import { useCompanyLocale } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { MONEY_KEYS, queryKeys } from "@/lib/api/queries/keys";
import { formatDateLong } from "@/lib/format";
import { labels } from "@/lib/labels";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

const t = labels.purchaseCost;

/** Clé de la liste « À compléter » : à vider avec le stock après une valorisation. */
export const COST_PENDING_KEY = ["stock", "cost-pending"] as const;

const PRIMARY = cn(
  "inline-flex min-h-bouton items-center justify-center rounded-bouton bg-stock px-5 text-[17px] font-bold text-primary-foreground",
  "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60",
);

/**
 * « Renseigner le prix d'achat » d'un article entré sans prix (prompt 46, bloc P, ADR 0138).
 *
 * Une seule écriture : le serveur valorise le stock en attente, refait le prix moyen et le
 * bénéfice des ventes déjà faites, dans une transaction. « 0 » est un vrai prix (gratuit),
 * jamais confondu avec un prix inconnu : le champ vide ne s'envoie pas.
 */
export function PurchaseCostForm({
  productId,
  name,
  onDone,
}: {
  productId: string;
  name: string;
  onDone?: () => void;
}) {
  const id = useId();
  const queryClient = useQueryClient();
  const [cost, setCost] = useState("");
  const [error, setError] = useState<string | null>(null);

  const save = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/inventory/products/{product_id}/purchase-cost", {
          params: { path: { product_id: productId } },
          body: { cost_price: cost },
        }),
      ),
    onSuccess: () => {
      for (const key of [
        COST_PENDING_KEY,
        queryKeys.stock.all,
        queryKeys.products.all,
        queryKeys.movements.all,
        ...MONEY_KEYS,
      ]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
      toast.success(t.filled(name));
      onDone?.();
    },
    onError: (failure) => {
      // Quelqu'un l'a renseigné juste avant : la liste se relit, rien n'est écrasé.
      void queryClient.invalidateQueries({ queryKey: COST_PENDING_KEY });
      setError(errorMessage(failure));
    },
  });

  return (
    <form
      className="flex flex-wrap items-end gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (cost === "" || save.isPending) return;
        setError(null);
        save.mutate();
      }}
    >
      <div className="flex-[1_1_200px]">
        <label htmlFor={`${id}-cout`} className="mb-1.5 block font-bold">
          {t.fillField}
        </label>
        <input
          id={`${id}-cout`}
          inputMode="numeric"
          autoComplete="off"
          aria-describedby={`${id}-aide`}
          value={cost}
          onChange={(event) => setCost(cleanAmount(event.target.value))}
          className={cn(
            fieldClasses("stock"),
            "min-h-[58px] w-full px-4 text-[22px] font-bold numeric",
          )}
        />
      </div>
      <button type="submit" className={PRIMARY} disabled={cost === "" || save.isPending}>
        {t.fillSave}
      </button>
      <p id={`${id}-aide`} className="basis-full text-petit text-muted-foreground">
        {t.fillHint}
      </p>
      <FieldError message={error} />
    </form>
  );
}

/** « À compléter » : les articles entrés sans prix d'achat, au gérant seul (ADR 0138). */
export function CostPendingView() {
  const { timeZone } = useCompanyLocale();
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({
    queryKey: [...COST_PENDING_KEY, page],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/inventory/cost-pending", {
          params: { query: { page, page_size: 50 } },
        }),
      ),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/inventory", label: labels.kit.nav.stock }} tone="stock" />
      <div>
        <h1 className="text-titre-page leading-[1.45]">{t.listTitle}</h1>
        <p className="mt-1 text-lg text-muted-foreground">{t.listIntro}</p>
      </div>
      {list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : !list.data ? (
        <Skeleton className="h-64" />
      ) : list.data.items.length === 0 ? (
        <p className="rounded-carte border border-border bg-card p-carte text-lg">{t.listEmpty}</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {list.data.items.map((row) => (
            <li
              key={row.product_id}
              className="flex flex-col gap-3 rounded-carte border border-border bg-card p-carte"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-3">
                <div className="min-w-0">
                  <Link
                    href={`/products/${row.product_id}`}
                    className="text-lg font-bold hover:underline"
                  >
                    {row.name}
                  </Link>
                  <p className="text-petit text-muted-foreground">
                    {row.cost_pending ? `${qtyWithUnit(row.qty_on_hand, row.unit)} · ` : ""}
                    {t.listLine(row.unknown_sale_lines)}
                    {" · "}
                    {t.since(formatDateLong(row.since, timeZone))}
                  </p>
                </div>
                {open !== row.product_id && (
                  <button type="button" className={PRIMARY} onClick={() => setOpen(row.product_id)}>
                    {t.fill}
                  </button>
                )}
              </div>
              {open === row.product_id && (
                <PurchaseCostForm
                  productId={row.product_id}
                  name={row.name}
                  onDone={() => setOpen(null)}
                />
              )}
            </li>
          ))}
        </ul>
      )}
      {list.data && list.data.total > list.data.page * list.data.page_size && (
        <button
          type="button"
          className="self-center font-bold text-ventes hover:underline"
          onClick={() => setPage((current) => current + 1)}
        >
          {labels.table.next}
        </button>
      )}
    </div>
  );
}
