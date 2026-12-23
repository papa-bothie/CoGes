"use client";

import { useQuery } from "@tanstack/react-query";

import { dataUrl } from "@/hooks/use-company-logo";
import { api } from "@/lib/api/client";
import { toApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/queries/keys";

/**
 * QR code du ticket (ADR 0151), lu par l'API avec le jeton dans l'en-tête et rendu en
 * adresse `data:` (utilisable par l'impression). `url` est `company.qr_url` du reçu :
 * `null` = pas de QR code, rien n'est lu ; un autre lien = une autre image.
 */
export function useReceiptQr(url: string | null | undefined): string | null {
  const query = useQuery({
    queryKey: queryKeys.receiptQr(url ?? null),
    enabled: Boolean(url),
    staleTime: Infinity,
    queryFn: async () => {
      const { data, error, response } = await api.GET("/api/v1/companies/me/receipt-qr", {
        parseAs: "blob",
      });
      if (!response.ok || !data) throw toApiError(response.status, error);
      return dataUrl(data as Blob);
    },
  });
  return url ? (query.data ?? null) : null;
}
