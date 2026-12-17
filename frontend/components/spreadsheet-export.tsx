"use client";

import { useMutation } from "@tanstack/react-query";
import { FileSpreadsheet, Loader2 } from "lucide-react";
import type { ReactNode } from "react";

import { FieldError } from "@/components/field-error";
import { SecondaryAction } from "@/components/kit/secondary-action";
import { errorMessage, toApiError } from "@/lib/api/errors";
import { attachmentName, saveBlob } from "@/lib/files";

/** Un fichier reçu de l'API (PDF ou Excel), enregistré sous le nom qu'elle donne. */
export async function saveResponse(
  result: { data?: unknown; error?: unknown; response: Response },
  fallback: string,
): Promise<void> {
  const { data, error, response } = result;
  if (!response.ok || !(data instanceof Blob)) throw toApiError(response.status, error);
  saveBlob(data, attachmentName(response.headers.get("Content-Disposition"), fallback));
}

/**
 * Un bouton qui télécharge tout de suite un fichier (prompt 49 F3, ADR 0149) : l'état du
 * stock en Excel, l'historique des transferts. L'erreur du serveur s'écrit dessous.
 */
export function DownloadButton({
  download,
  icon = <FileSpreadsheet className="size-5" aria-hidden />,
  disabled = false,
  children,
}: {
  download: () => Promise<void>;
  disabled?: boolean;
  icon?: ReactNode;
  children: ReactNode;
}) {
  const run = useMutation({ meta: { toastError: false }, mutationFn: download });
  return (
    <div className="flex flex-col gap-1.5">
      <SecondaryAction onClick={() => run.mutate()} disabled={disabled || run.isPending}>
        {run.isPending ? <Loader2 className="size-5 animate-spin" aria-hidden /> : icon}
        {children}
      </SecondaryAction>
      <FieldError message={run.error ? errorMessage(run.error) : undefined} />
    </div>
  );
}
