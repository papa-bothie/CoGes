"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Truck } from "lucide-react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";

import { usePermission } from "@/hooks/use-permission";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";
import { labels } from "@/lib/labels";
import { displayNumber } from "@/lib/units";

const t = labels.deliveries;

/**
 * Les bons non annulés d'une vente (une vente se livre en plusieurs fois, ADR 0139), du
 * plus récent au plus ancien ; `undefined` sans le droit.
 */
export function useSaleDeliveryNotes(saleId: string, enabled = true) {
  const canRead = usePermission("deliveries:read");
  return useQuery({
    queryKey: queryKeys.deliveries.list({ sale_id: saleId }),
    queryFn: async () => {
      const page = await unwrap(
        api.GET("/api/v1/delivery-notes", { params: { query: { sale_id: saleId } } }),
      );
      return page.items.filter((item) => item.status !== "cancelled");
    },
    enabled: canRead && enabled,
  });
}

/** Ce qui reste à livrer de la vente : le bouton « Livrer le reste » en dépend. */
export function useDeliveryRemaining(saleId: string, enabled = true) {
  const canRead = usePermission("deliveries:read");
  return useQuery({
    queryKey: queryKeys.deliveries.remaining(saleId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/delivery-notes/remaining", { params: { query: { sale_id: saleId } } }),
      ),
    enabled: canRead && enabled,
  });
}

/**
 * Bons de livraison sur la fiche d'une vente validée (ADR 0136, 0139) : une tuile par bon
 * vivant, puis « Bon de livraison » (aucun bon) ou « Livrer le reste » (des bons, et
 * encore de la marchandise à livrer). Le bon créé est prérempli avec le reste à livrer ;
 * ses quantités se changent sur sa fiche.
 */
export function DeliveryNoteButton({ saleId, className }: { saleId: string; className: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const canCreate = usePermission("deliveries:create");
  const notes = useSaleDeliveryNotes(saleId);
  const remaining = useDeliveryRemaining(saleId);
  const create = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(api.POST("/api/v1/delivery-notes", { body: { sale_id: saleId, show_prices: false } })),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.deliveries.all });
      await queryClient.invalidateQueries({ queryKey: queryKeys.sales.all });
      router.push(`/sales/deliveries/${created.id}`);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  if (notes.data === undefined) return null;
  const more = canCreate && remaining.data?.has_remaining === true;
  return (
    <>
      {notes.data.map((note) => (
        <button
          key={note.id}
          type="button"
          onClick={() => router.push(`/sales/deliveries/${note.id}`)}
          className={className}
        >
          <Truck className="size-7" aria-hidden />
          {t.openNote(displayNumber(note.delivery_no))}
        </button>
      ))}
      {more && (
        <button
          type="button"
          disabled={create.isPending}
          onClick={() => create.mutate()}
          className={className}
        >
          {create.isPending ? (
            <Loader2 className="size-7 animate-spin" aria-hidden />
          ) : (
            <Truck className="size-7" aria-hidden />
          )}
          {notes.data.length > 0 ? t.deliverRest : t.fromSale}
        </button>
      )}
    </>
  );
}
