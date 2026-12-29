"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { DraftBanner } from "@/components/draft-banner";
import { FieldError } from "@/components/field-error";
import { PlaceChip } from "@/components/inventory/place-tone";
import { ProductSquare } from "@/components/kit/list-row";
import { QuantityStepper } from "@/components/kit/quantity-stepper";
import { fieldClasses } from "@/components/kit/rubrique";
import { SearchList } from "@/components/kit/search-list";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { BarcodeScanButton } from "@/components/products/barcode-scanner";
import { useDraft } from "@/hooks/use-draft";
import { useCompanyLocale } from "@/hooks/use-me";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import { parseDecimalInput, toInputDecimal } from "@/lib/decimal";
import { cleanScannedCode } from "@/lib/delivery-scan";
import { formatDateTime } from "@/lib/format";
import { labels } from "@/lib/labels";
import type { Place } from "@/lib/locations";
import { fitsUnit, qtyWithUnit } from "@/lib/units";
import { cn } from "@/lib/utils";

import { gapText, MomentField, momentIso, NOW, type CountLine, type CountMoment } from "./shared";
import type { StockCount } from "./shared";

const t = labels.stockCount;
const e = t.entry;

/** Ce que l'on compte : une ligne de l'inventaire, ou un article né depuis l'ouverture. */
type Target = Pick<CountLine, "product_id" | "product_name" | "unit" | "photo"> & {
  line: CountLine | null;
};

const fromLine = (line: CountLine): Target => ({
  product_id: line.product_id,
  product_name: line.product_name,
  unit: line.unit,
  photo: line.photo,
  line,
});

const DRAFT_FIELDS = ["productId", "place", "qty", "remark", "earlier", "at"] as const;
const DRAFT_MEANINGFUL = ["qty", "remark"] as const;

/**
 * Compter : on cherche ou on scanne un article, on tape la quantité, on enregistre, et le
 * champ de recherche est prêt pour le suivant. Rien ne touche au stock avant la validation.
 */
export function CountEntry({
  count,
  picked,
  onPicked,
}: {
  count: StockCount;
  picked: CountLine | null;
  onPicked: (line: CountLine | null) => void;
}) {
  const { timeZone } = useCompanyLocale();
  const queryClient = useQueryClient();
  const both = count.place === "both";
  const [place, setPlace] = useState<Place>(
    picked?.place ?? (count.place === "reserve" ? "reserve" : "store"),
  );
  const [target, setTarget] = useState<Target | null>(picked ? fromLine(picked) : null);
  const [qty, setQty] = useState("");
  const [remark, setRemark] = useState(picked?.remark ?? "");
  const [moment, setMoment] = useState<CountMoment>(NOW);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const area = useRef<HTMLDivElement>(null);

  const lines = (query: { search?: string; product_id?: string; at?: Place }) =>
    unwrap(
      api.GET("/api/v1/stock-counts/{count_id}/lines", {
        params: {
          path: { count_id: count.id },
          query: {
            search: query.search,
            product_id: query.product_id,
            place: query.at ?? place,
            page_size: 20,
          },
        },
      }),
    ).then((page) => page.items);

  const reset = () => {
    setTarget(null);
    onPicked(null);
    setQty("");
    setRemark("");
    setMoment(NOW);
    setError(null);
  };
  const choose = (next: Target) => {
    setTarget(next);
    setQty("");
    setRemark(next.line?.remark ?? "");
    setError(null);
    setSaved(null);
  };

  const save = useMutation({
    meta: { toastError: false },
    mutationFn: ({ item, value }: { item: Target; value: string | null }) =>
      unwrap(
        api.POST("/api/v1/stock-counts/{count_id}/entries", {
          params: { path: { count_id: count.id } },
          body: {
            product_id: item.product_id,
            place,
            qty: value,
            remark: value === null ? null : remark.trim() || null,
            counted_at: value === null ? undefined : (momentIso(moment, timeZone) ?? undefined),
          },
        }),
      ),
    onSuccess: (line) => {
      const name = line.product_name;
      const shown = line.counted_qty === null ? null : qtyWithUnit(line.counted_qty, line.unit);
      setSaved(
        shown === null
          ? e.cleared(name)
          : count.print_expected && line.gap !== null && Number(line.gap) !== 0
            ? e.savedGap(name, shown, gapText(line.gap, line.unit))
            : e.saved(name, shown),
      );
      draft.clear();
      reset();
      void queryClient.invalidateQueries({ queryKey: queryKeys.stockCounts.all });
      // Prêt pour l'article suivant, sans toucher l'écran (douchette comprise).
      area.current?.querySelector<HTMLInputElement>('input[role="combobox"]')?.focus();
    },
    onError: (failure) => setError(errorMessage(failure)),
  });

  const draft = useDraft(
    {
      formId: "stock-count-entry",
      version: 1,
      fields: DRAFT_FIELDS,
      meaningful: DRAFT_MEANINGFUL,
      objectId: count.id,
      busy: save.isPending,
    },
    {
      productId: target?.product_id ?? "",
      place,
      qty,
      remark: target ? remark : "",
      earlier: moment.earlier,
      at: moment.at,
    },
    (fields) => {
      const at: Place = fields.place === "reserve" ? "reserve" : "store";
      if (both) setPlace(at);
      setQty(typeof fields.qty === "string" ? fields.qty : "");
      setRemark(typeof fields.remark === "string" ? fields.remark : "");
      if (fields.earlier === true) {
        setMoment({ earlier: true, at: typeof fields.at === "string" ? fields.at : "" });
      }
      if (typeof fields.productId === "string" && fields.productId) {
        void lines({ product_id: fields.productId, at })
          .then(([line]) => line && setTarget(fromLine(line)))
          .catch(() => undefined);
      }
    },
  );

  // Un article choisi : la quantité se tape tout de suite.
  const targetId = target?.product_id;
  useEffect(() => {
    if (targetId) panel.current?.querySelector("input")?.focus();
  }, [targetId]);

  /** Les lignes de l'inventaire ; à défaut, un article du stock créé depuis l'ouverture. */
  const find = async (term: string): Promise<Target[]> => {
    const found = await lines({ search: term || undefined });
    if (found.length > 0 || !term) return found.map(fromLine);
    const stock = await unwrap(
      api.GET("/api/v1/inventory/stock", { params: { query: { search: term, page_size: 10 } } }),
    );
    return stock.items
      .filter((item) => item.is_stock_tracked)
      .map((item) => ({
        product_id: item.product_id,
        product_name: item.name,
        unit: item.unit,
        photo: item.photo ?? null,
        line: null,
      }));
  };

  const scan = async (raw: string) => {
    const code = cleanScannedCode(raw);
    if (!code) return;
    setSaved(null);
    try {
      const [first] = await find(code);
      if (first) choose(first);
      else setError(e.unknown);
    } catch (failure) {
      setError(errorMessage(failure));
    }
  };

  const submit = () => {
    if (!target) return;
    const value = parseDecimalInput(qty);
    if (value === null) return setError(e.invalid);
    if (!fitsUnit(value, target.unit)) return setError(e.whole);
    if (momentIso(moment, timeZone) === null) return setError(t.sheet.whenMissing);
    setError(null);
    save.mutate({ item: target, value });
  };

  const line = target?.line;
  return (
    <section
      ref={area}
      aria-label={e.title}
      className="flex flex-col gap-4 rounded-carte border border-border bg-card p-carte"
    >
      <h2 className="text-titre-carte">{e.title}</h2>
      {draft.restored && target && (
        <DraftBanner
          onClear={() => {
            draft.clear();
            reset();
          }}
        />
      )}
      {both && (
        <div role="group" aria-label={e.where} className="flex flex-wrap gap-2.5">
          {(["store", "reserve"] as const).map((value) => (
            <PlaceChip
              key={value}
              place={value}
              selected={place === value}
              onClick={() => {
                if (value === place) return;
                setPlace(value);
                reset();
              }}
            >
              {t.place[value]}
            </PlaceChip>
          ))}
        </div>
      )}

      {saved && (
        <p
          role="status"
          className="flex items-center gap-2 rounded-champ bg-ventes-teinte px-4 py-3 font-bold text-ventes-encre"
        >
          <Check className="size-5 shrink-0" aria-hidden />
          {saved}
        </p>
      )}

      <BarcodeScanButton
        onScan={(code) => void scan(code)}
        label={e.scan}
        variant="stock"
        restoreFocus={false}
        className="min-h-[56px] w-full text-[19px] sm:w-auto sm:self-start"
      />
      <SearchList
        label={e.search}
        search={find}
        queryKey={[...queryKeys.stockCounts.lines(count.id, { place }), "search"]}
        itemKey={(item) => item.product_id}
        renderItem={(item) => (
          <span className="flex items-center justify-between gap-3">
            <span className="min-w-0 font-bold">{item.product_name}</span>
            {item.line?.counted_qty != null && (
              <span className="flex shrink-0 items-center gap-1 text-petit font-bold text-ventes-encre">
                <Check className="size-4" aria-hidden />
                {qtyWithUnit(item.line.counted_qty, item.unit)}
              </span>
            )}
          </span>
        )}
        onSelect={choose}
        onCode={(code) => void scan(code)}
      />

      {!target && <FieldError message={error} />}
      {target && (
        <div ref={panel} className="flex flex-col gap-4 rounded-tuile bg-stock-teinte p-4">
          <div className="flex items-center gap-3">
            <ProductSquare name={target.product_name} photo={target.photo} />
            <div className="min-w-0">
              <p className="text-libelle">{target.product_name}</p>
              {count.print_expected && line && (
                <p className="text-encre-2 tabular-nums">
                  {e.expected(qtyWithUnit(line.expected_qty, target.unit))}
                </p>
              )}
              {line?.counted_qty != null && line.counted_at && (
                <p className="text-petit font-bold text-stock-encre tabular-nums">
                  {e.already(
                    qtyWithUnit(line.counted_qty, target.unit),
                    line.counted_by_name ?? "",
                    formatDateTime(line.counted_at, timeZone),
                  )}
                </p>
              )}
            </div>
          </div>
          <form
            className="flex flex-col gap-4"
            onSubmit={(event) => {
              event.preventDefault();
              submit();
            }}
          >
            <div className="flex flex-col gap-1.5">
              <p className="font-bold">{e.quantity}</p>
              <QuantityStepper
                value={qty}
                onChange={(value) => {
                  setQty(value);
                  setError(null);
                }}
                itemName={target.product_name}
                inputLabel={e.quantityOf(target.product_name)}
                unit={target.unit}
                rubrique="stock"
                size="grand"
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <label htmlFor="count-remark" className="font-bold">
                {e.remark}
              </label>
              <input
                id="count-remark"
                type="text"
                autoComplete="off"
                maxLength={200}
                placeholder={e.remarkHint}
                value={remark}
                onChange={(event) => setRemark(event.target.value)}
                className={cn(fieldClasses("stock"), "min-h-12 w-full px-4 text-corps")}
              />
            </div>
            {moment.earlier ? (
              <MomentField value={moment} onChange={setMoment} />
            ) : (
              <button
                type="button"
                onClick={() => setMoment({ earlier: true, at: moment.at })}
                className="inline-flex min-h-12 items-center self-start font-bold text-stock-encre underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                {e.earlier}
              </button>
            )}
            <FieldError message={error} />
            <div className="flex flex-wrap gap-3">
              <button
                type="submit"
                disabled={save.isPending}
                className="inline-flex min-h-[56px] flex-1 items-center justify-center gap-2 rounded-bouton bg-stock px-6 text-[19px] font-bold text-primary-foreground outline-none hover:bg-stock/90 focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50"
              >
                {save.isPending && <Loader2 className="size-5 animate-spin" aria-hidden />}
                {e.save}
              </button>
              <SecondaryAction
                className="min-h-[56px]"
                onClick={() => {
                  draft.clear();
                  reset();
                }}
              >
                {e.close}
              </SecondaryAction>
            </div>
            {line?.counted_qty != null && (
              <SecondaryAction
                disabled={save.isPending}
                onClick={() => save.mutate({ item: target, value: null })}
              >
                {e.uncount}
              </SecondaryAction>
            )}
          </form>
          {line && line.counted_at && <EntryHistory countId={count.id} line={line} />}
        </div>
      )}

      <Remaining count={count} place={both ? place : undefined} onPick={choose} />
    </section>
  );
}

/** Qui a compté quoi, et quand : la dernière saisie compte, les autres restent lisibles. */
function EntryHistory({ countId, line }: { countId: string; line: CountLine }) {
  const { timeZone } = useCompanyLocale();
  const history = useQuery({
    queryKey: queryKeys.stockCounts.entries(countId, line.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/stock-counts/{count_id}/lines/{line_id}/entries", {
          params: { path: { count_id: countId, line_id: line.id } },
        }),
      ),
  });
  const items = history.data?.items ?? [];
  if (items.length < 2) return null;
  return (
    <div className="flex flex-col gap-1">
      <h3 className="font-bold">{e.history}</h3>
      <ul className="flex flex-col gap-1 text-petit tabular-nums">
        {items.map((item) => {
          const source = e.source[item.source];
          return (
            <li key={item.id}>
              {e.historyLine(
                item.qty === null ? e.historyBlank : qtyWithUnit(toQty(item.qty), line.unit),
                item.by_name,
                formatDateTime(item.counted_at, timeZone),
              )}
              {source && ` (${source})`}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

const toQty = (value: string) => toInputDecimal(value).replace(",", ".");

/** « Reste à compter » : les prochains articles, à toucher pour les compter. */
function Remaining({
  count,
  place,
  onPick,
}: {
  count: StockCount;
  place: Place | undefined;
  onPick: (target: Target) => void;
}) {
  const query = { show: "uncounted" as const, place, page_size: 10 };
  const rest = useQuery({
    queryKey: queryKeys.stockCounts.lines(count.id, query),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/stock-counts/{count_id}/lines", {
          params: { path: { count_id: count.id }, query },
        }),
      ),
  });
  if (!rest.data) return null;
  return (
    <div className="flex flex-col gap-2 border-t border-filet pt-4">
      <h3 className="font-bold">{t.remaining}</h3>
      {rest.data.items.length === 0 ? (
        <p className="text-encre-2">{t.remainingDone}</p>
      ) : (
        <ul className="flex flex-col">
          {rest.data.items.map((line) => (
            <li key={line.id}>
              <button
                type="button"
                onClick={() => onPick(fromLine(line))}
                className="flex min-h-14 w-full items-center gap-3 rounded-mini px-2 text-left outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                <span className="min-w-0 flex-1 font-bold">{line.product_name}</span>
                <span className="shrink-0 text-petit text-muted-foreground">
                  {line.category_name}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
