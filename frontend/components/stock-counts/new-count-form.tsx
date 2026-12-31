"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";

import { BackLink } from "@/components/back-link";
import { FieldError } from "@/components/field-error";
import { CategoryScope } from "@/components/inventory/category-scope";
import { PlaceChip } from "@/components/inventory/place-tone";
import { Chip } from "@/components/kit/chip";
import { LockedFeatureCard } from "@/components/locked-feature";
import { Skeleton } from "@/components/ui/skeleton";
import { useStockPlaces } from "@/hooks/use-stock-places";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";

import { useCanCountPlan, type StockCount } from "./shared";

const t = labels.stockCount;
const f = t.form;
const PLACES = ["store", "reserve", "both"] as const;

/** « Nouvel inventaire » : le lieu (s'il y a un dépôt), l'étendue, la quantité attendue. */
export function NewCountForm() {
  const id = useId();
  const router = useRouter();
  const queryClient = useQueryClient();
  const allowed = useCanCountPlan();
  const places = useStockPlaces();
  const [place, setPlace] = useState<StockCount["place"]>("store");
  const [categories, setCategories] = useState<string[] | null>(null);
  const [printExpected, setPrintExpected] = useState(true);
  const [missing, setMissing] = useState(false);
  const hasDepot = places.hasReserve && places.canUseReserve;

  const open = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/stock-counts", {
          body: {
            place: hasDepot ? place : "store",
            category_ids: categories ?? [],
            print_expected: printExpected,
          },
        }),
      ),
    onSuccess: (count) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.stockCounts.all });
      router.push(`/inventory/counts/${count.id}`);
    },
  });

  const submit = () => {
    if (categories?.length === 0) {
      setMissing(true);
      return;
    }
    open.mutate();
  };

  return (
    <div className="mx-auto flex max-w-page flex-col gap-5">
      <BackLink fallback={{ href: "/inventory/counts", label: t.title }} tone="stock" />
      <h1 className="text-titre-page leading-[1.45] tracking-[-0.01em]">{t.create}</h1>
      {allowed === undefined || places.loading ? (
        <Skeleton className="h-64 w-full rounded-carte" />
      ) : !allowed ? (
        <LockedFeatureCard
          title={t.locked.title}
          description={t.locked.description}
          className="border border-border bg-card"
        />
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
          className="flex flex-col gap-6 rounded-carte border border-border bg-card p-carte"
        >
          {hasDepot && (
            <div className="flex flex-col gap-2.5">
              <p id={`${id}-where`} className="text-libelle">
                {f.where}
              </p>
              <div role="group" aria-labelledby={`${id}-where`} className="flex flex-wrap gap-2.5">
                {PLACES.map((value) =>
                  value === "both" ? (
                    <Chip
                      key={value}
                      rubrique="stock"
                      selected={place === value}
                      onClick={() => setPlace(value)}
                    >
                      {t.place[value]}
                    </Chip>
                  ) : (
                    <PlaceChip
                      key={value}
                      place={value}
                      selected={place === value}
                      onClick={() => setPlace(value)}
                    >
                      {t.place[value]}
                    </PlaceChip>
                  ),
                )}
              </div>
            </div>
          )}

          <CategoryScope
            label={f.what}
            value={categories}
            onChange={(next) => {
              setMissing(false);
              setCategories(next);
            }}
            error={missing ? f.noCategory : undefined}
          />

          <label className="flex min-h-12 items-start gap-3">
            <input
              type="checkbox"
              checked={printExpected}
              onChange={(event) => setPrintExpected(event.target.checked)}
              aria-describedby={`${id}-print`}
              className="mt-1 size-6 shrink-0 accent-stock"
            />
            <span>
              <span className="block text-libelle">{f.print}</span>
              <span id={`${id}-print`} className="block text-encre-2">
                {f.printHint}
              </span>
            </span>
          </label>

          <FieldError message={open.error ? errorMessage(open.error) : undefined} />
          <button
            type="submit"
            disabled={open.isPending}
            className="inline-flex min-h-[60px] items-center justify-center gap-2.5 rounded-bouton bg-stock px-[22px] text-[19px] font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50"
          >
            {open.isPending && <Loader2 className="size-5 animate-spin" aria-hidden />}
            {f.submit}
          </button>
          <p className="text-encre-2">{f.hint}</p>
        </form>
      )}
    </div>
  );
}
