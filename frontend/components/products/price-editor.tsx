"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { FieldError } from "@/components/field-error";
import { cleanAmount } from "@/components/kit/amount-field";
import { Chip } from "@/components/kit/chip";
import { fieldClasses } from "@/components/kit/rubrique";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useCompanyLocale } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { MONEY_KEYS, queryKeys } from "@/lib/api/queries/keys";
import type { StockLine } from "@/lib/api/queries/stock";
import type { Schemas } from "@/lib/api/schema";
import { formatAmount, formatQty } from "@/lib/format";
import { labels } from "@/lib/labels";
import { placeQty } from "@/lib/locations";
import { wholeUnits } from "@/lib/payment-amount";
import { stockRecount, type StockRecount } from "@/lib/purchase-price";
import { qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

type Product = Schemas["ProductRead"];
type CostReason = NonNullable<Schemas["ProductPriceUpdate"]["cost_reason"]>;

const t = labels.stockScreens.sheet;
const p = labels.purchasePrice;
const REASONS: readonly CostReason[] = ["typing_error", "supplier_price", "other"];
const FIELD = cn(fieldClasses("stock"), "min-h-[58px] px-4 text-[22px] font-bold numeric");
const PRIMARY = cn(
  "inline-flex min-h-bouton items-center justify-center rounded-bouton bg-stock px-5 text-[17px] font-bold text-primary-foreground",
  "outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60",
);
const SECONDARY = cn(
  "inline-flex min-h-bouton items-center justify-center rounded-bouton border-2 border-input bg-card px-5 text-[17px] font-bold",
  "outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60",
);

/**
 * « Changer les prix » : vente et achat tapés librement, un nouvel intervalle de prix. Sans
 * `costs:read`, le prix de vente seul : le serveur garde le prix d'achat en cours (ADR 0137).
 *
 * Un prix d'achat nouveau devient tout de suite le coût du stock en place (ADR 0156) : une
 * fenêtre l'annonce, avec la valeur avant et après, et rien ne part sans « Confirmer ».
 */
export function PriceEditor({
  product,
  line,
  stockReady,
  hasReserve,
  withCost,
  onDone,
}: {
  product: Product;
  line: StockLine | undefined;
  /** Le stock est lu : avant, on ne sait pas quoi annoncer, un prix d'achat ne part pas. */
  stockReady: boolean;
  hasReserve: boolean;
  withCost: boolean;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const { currency } = useCompanyLocale();
  const key = useIdempotencyKey();
  const shownCost = product.cost_price ? wholeUnits(product.cost_price).toString() : "";
  const [price, setPrice] = useState(wholeUnits(product.unit_price).toString());
  const [cost, setCost] = useState(shownCost);
  const [asked, setAsked] = useState<(StockRecount & { force: boolean }) | null>(null);
  const [reason, setReason] = useState<CostReason | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Champ non touché : le prix exact de la fiche, jamais sa valeur arrondie au franc, qui
  // passerait pour un prix changé et recompterait le stock.
  const nextCost = cost === shownCost ? (product.cost_price ?? null) : cost || null;
  const money = (value: string) => formatAmount(value, currency);

  const change = useMutation({
    meta: { toastError: false },
    mutationFn: (recount: (StockRecount & { force: boolean }) | null) =>
      unwrap(
        api.POST("/api/v1/products/{product_id}/prices", {
          params: { path: { product_id: product.id } },
          headers: key.headers,
          body: withCost
            ? {
                unit_price: price,
                cost_price: nextCost,
                ...(recount && reason ? { cost_reason: reason } : {}),
                ...(recount?.force ? { revalue_stock: true } : {}),
              }
            : { unit_price: price },
        }),
      ),
    onSuccess: (_saved, recount) => {
      key.renew();
      for (const root of [
        queryKeys.products.all,
        queryKeys.stock.all,
        queryKeys.movements.all,
        ...MONEY_KEYS,
      ]) {
        void queryClient.invalidateQueries({ queryKey: root });
      }
      toast.success(recount ? p.done(money(recount.to)) : t.saved);
      onDone();
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  /** Une demande différente porte une clé neuve ; la même, relancée, garde la sienne. */
  function edit(apply: () => void) {
    apply();
    key.renew();
    setError(null);
  }

  function submit(force: boolean) {
    setError(null);
    const recount = withCost ? stockRecount(line, product.cost_price, nextCost, force) : null;
    if (recount) setAsked({ ...recount, force });
    else change.mutate(null);
  }

  // Prix changé avant l'ADR 0156, ou livraisons à d'autres prix : le stock est compté à un
  // autre coût que la fiche. Proposé, jamais fait d'office.
  const older =
    withCost && cost === shownCost
      ? stockRecount(line, product.cost_price, product.cost_price ?? null, true)
      : null;
  const showOlder = older !== null && money(older.from) !== money(older.to);

  return (
    <section className="flex flex-wrap items-end gap-4 rounded-carte border-2 border-stock-anneau bg-card p-carte">
      <label className="flex-[1_1_200px]">
        <span className="mb-1.5 block font-bold">{t.salePrice}</span>
        <input
          inputMode="numeric"
          autoComplete="off"
          value={price}
          onChange={(event) => edit(() => setPrice(cleanAmount(event.target.value)))}
          className={FIELD}
        />
      </label>
      {withCost && (
        <label className="flex-[1_1_200px]">
          <span className="mb-1.5 block font-bold">{t.buyPrice}</span>
          <input
            inputMode="numeric"
            autoComplete="off"
            value={cost}
            onChange={(event) => edit(() => setCost(cleanAmount(event.target.value)))}
            className={FIELD}
          />
        </label>
      )}
      <button
        type="button"
        className={PRIMARY}
        disabled={!price || change.isPending || (withCost && cost !== shownCost && !stockReady)}
        onClick={() => submit(false)}
      >
        {t.save}
      </button>
      {showOlder && (
        <div className="flex basis-full flex-wrap items-center gap-3 border-t border-filet pt-4">
          <p className="flex-[1_1_200px] font-bold">{p.countedAt(money(older.from))}</p>
          <button
            type="button"
            className={SECONDARY}
            disabled={!price || change.isPending}
            onClick={() => submit(true)}
          >
            {p.countAt(money(older.to))}
          </button>
        </div>
      )}
      {!asked && <FieldError message={error} />}

      <Dialog
        open={asked !== null}
        onOpenChange={(open) => {
          if (open || change.isPending) return;
          setAsked(null);
          setError(null);
        }}
      >
        <DialogContent>
          {asked && (
            <>
              <DialogHeader>
                <DialogTitle>{p.title}</DialogTitle>
                <DialogDescription className="text-corps text-foreground">
                  {p.effect(
                    hasReserve
                      ? p.places(
                          qtyWithUnit(asked.qty, product.unit),
                          formatQty(placeQty(line, "store")),
                          formatQty(placeQty(line, "reserve")),
                        )
                      : qtyWithUnit(asked.qty, product.unit),
                    money(asked.to),
                    money(asked.from),
                  )}
                </DialogDescription>
              </DialogHeader>
              <p className="font-bold numeric">
                {p.value(money(asked.valueFrom), money(asked.valueTo))}
              </p>
              <p>{p.past}</p>
              <div role="group" aria-label={p.why} className="flex flex-col gap-2">
                <p className="font-bold" aria-hidden>
                  {p.why}
                </p>
                <div className="flex flex-wrap gap-2">
                  {REASONS.map((value) => (
                    <Chip
                      key={value}
                      rubrique="stock"
                      selected={reason === value}
                      disabled={change.isPending}
                      onClick={() => edit(() => setReason(reason === value ? null : value))}
                    >
                      {p.reasons[value]}
                    </Chip>
                  ))}
                </div>
              </div>
              <FieldError message={error} />
              <DialogFooter>
                <Button
                  variant="outline"
                  disabled={change.isPending}
                  onClick={() => {
                    setAsked(null);
                    setError(null);
                  }}
                >
                  {labels.common.cancel}
                </Button>
                <Button disabled={change.isPending} onClick={() => change.mutate(asked)}>
                  {p.confirm}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </section>
  );
}
