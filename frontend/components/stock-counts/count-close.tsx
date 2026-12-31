"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { FieldError } from "@/components/field-error";
import { ChoiceGroup } from "@/components/kit/choice-group";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage, isApiError } from "@/lib/api/errors";
import { useIdempotencyKey } from "@/lib/api/idempotency";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";

import type { StockCount } from "./shared";

const c = labels.stockCount.close;
const RECOUNT = "stock_count_recount_needed";

type Blocked = { line_id: string; name: string; place: "store" | "reserve" };

/** Les articles que le refus demande de recompter (`details.products`). */
function blockedProducts(error: unknown): Blocked[] {
  if (!isApiError(error) || error.code !== RECOUNT) return [];
  return Array.isArray(error.details.products) ? (error.details.products as Blocked[]) : [];
}

/**
 * « Valider l'inventaire » : corrige tout le stock en une fois. Les articles non comptés
 * restent tels quels, sauf demande expresse de les mettre à 0.
 */
export function ValidateButton({ count }: { count: StockCount }) {
  const queryClient = useQueryClient();
  const idempotency = useIdempotencyKey();
  const [open, setOpen] = useState(false);
  const [rest, setRest] = useState<"keep" | "zero">("keep");
  const [sure, setSure] = useState(false);
  const totals = useQuery({
    queryKey: queryKeys.stockCounts.lines(count.id, { totals: true }),
    enabled: open,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/stock-counts/{count_id}/lines", {
          params: { path: { count_id: count.id }, query: { show: "gap", page_size: 1 } },
        }),
      ),
  });
  const validate = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/stock-counts/{count_id}/validate", {
          params: { path: { count_id: count.id } },
          body: { zero_uncounted: rest === "zero" },
          headers: idempotency.headers,
        }),
      ),
    onSuccess: () => {
      idempotency.renew();
      setOpen(false);
      toast.success(c.done);
      for (const key of [
        queryKeys.stockCounts.all,
        queryKeys.stock.all,
        queryKeys.products.all,
        queryKeys.movements.all,
        queryKeys.dashboard,
      ]) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    },
  });
  const uncounted = count.line_count - count.counted_count;
  const blocked = blockedProducts(validate.error);
  const zeroing = uncounted > 0 && rest === "zero";

  return (
    <>
      <button
        type="button"
        disabled={count.counted_count === 0}
        onClick={() => {
          validate.reset();
          setRest("keep");
          setSure(false);
          setOpen(true);
        }}
        className="inline-flex min-h-[60px] w-full items-center justify-center rounded-bouton bg-stock px-[22px] text-[19px] font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {c.validate}
      </button>
      <Dialog open={open} onOpenChange={(next) => !validate.isPending && setOpen(next)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{c.title}</DialogTitle>
            <DialogDescription>
              {totals.data && `${c.text(totals.data.totals.gap_count)} `}
              {c.final}
            </DialogDescription>
          </DialogHeader>
          {uncounted > 0 && (
            <div className="flex flex-col gap-3">
              <p className="font-bold">{c.uncounted(uncounted)}</p>
              <ChoiceGroup
                label={c.uncounted(uncounted)}
                rubrique="stock"
                value={rest}
                onValueChange={(next) => {
                  setRest(next);
                  setSure(false);
                }}
                choices={[
                  { value: "keep", label: c.keep },
                  { value: "zero", label: c.zero },
                ]}
              />
              {zeroing && (
                <label className="flex min-h-12 items-center gap-3 font-bold">
                  <input
                    type="checkbox"
                    checked={sure}
                    onChange={(event) => setSure(event.target.checked)}
                    className="size-6 shrink-0 accent-stock"
                  />
                  {c.zeroSure(uncounted)}
                </label>
              )}
            </div>
          )}
          {blocked.length > 0 ? (
            <div role="alert" className="rounded-champ bg-depenses-teinte p-4 text-depenses-encre">
              <p className="font-bold">{c.recount}</p>
              <ul className="mt-1 list-disc pl-5">
                {blocked.map((item) => (
                  <li key={item.line_id}>
                    {item.name}
                    {count.place === "both" && ` (${labels.stockCount.place[item.place]})`}
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <FieldError message={validate.error ? errorMessage(validate.error) : undefined} />
          )}
          <DialogFooter>
            <Button
              type="button"
              className="min-h-12 text-corps"
              variant="outline"
              disabled={validate.isPending}
              onClick={() => setOpen(false)}
            >
              {c.cancel}
            </Button>
            <Button
              type="button"
              className="min-h-12 text-corps"
              disabled={validate.isPending || (zeroing && !sure)}
              onClick={() => validate.mutate()}
            >
              {validate.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {c.confirm}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** « Abandonner » : ferme l'inventaire sans toucher au stock (permis sur toute offre). */
export function AbandonButton({ count }: { count: StockCount }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const abandon = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/stock-counts/{count_id}/abandon", {
          params: { path: { count_id: count.id } },
        }),
      ),
    onSuccess: () => {
      setOpen(false);
      toast.success(c.abandoned);
      void queryClient.invalidateQueries({ queryKey: queryKeys.stockCounts.all });
    },
  });
  return (
    <>
      <SecondaryAction className="min-h-[60px]" onClick={() => setOpen(true)}>
        {c.abandon}
      </SecondaryAction>
      <Dialog open={open} onOpenChange={(next) => !abandon.isPending && setOpen(next)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{c.abandonTitle}</DialogTitle>
            <DialogDescription>{c.abandonText}</DialogDescription>
          </DialogHeader>
          <FieldError message={abandon.error ? errorMessage(abandon.error) : undefined} />
          <DialogFooter>
            <Button
              type="button"
              className="min-h-12 text-corps"
              variant="outline"
              onClick={() => setOpen(false)}
            >
              {c.cancel}
            </Button>
            <Button
              type="button"
              className="min-h-12 text-corps"
              disabled={abandon.isPending}
              onClick={() => abandon.mutate()}
            >
              {abandon.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {c.abandonConfirm}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
