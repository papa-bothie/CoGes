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
 * Le bon de livraison vivant d'une vente (`null` s'il n'y en a pas, ou seulement des bons
 * annulés : un bon annulé se refait) ; `undefined` sans le droit.
 */
export function useSaleDeliveryNote(saleId: string, enabled = true) {
  const canRead = usePermission("deliveries:read");
  return useQuery({
    queryKey: queryKeys.deliveries.list({ sale_id: saleId }),
    queryFn: async () => {
      const page = await unwrap(
        api.GET("/api/v1/delivery-notes", { params: { query: { sale_id: saleId } } }),
      );
      return page.items.find((item) => item.status !== "cancelled") ?? null;
    },
    enabled: canRead && enabled,
  });
}

/**
 * « Bon de livraison » sur la fiche d'une vente validée (ADR 0136) : ouvre le bon s'il
 * existe, sinon le crée (un seul par vente) puis l'ouvre pour l'adresse.
 */
export function DeliveryNoteButton({ saleId, className }: { saleId: string; className: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const canCreate = usePermission("deliveries:create");
  const note = useSaleDeliveryNote(saleId);
  const create = useMutation({
    meta: { toastError: false },
    mutationFn: () =>
      unwrap(api.POST("/api/v1/delivery-notes", { body: { sale_id: saleId, show_prices: false } })),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.deliveries.all });
      router.push(`/sales/deliveries/${created.id}`);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  if (note.data === undefined) return null;
  if (note.data) {
    return (
      <button
        type="button"
        onClick={() => router.push(`/sales/deliveries/${note.data!.id}`)}
        className={className}
      >
        <Truck className="size-7" aria-hidden />
        {t.openNote(displayNumber(note.data.delivery_no))}
      </button>
    );
  }
  if (!canCreate) return null;
  return (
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
      {t.fromSale}
    </button>
  );
}
