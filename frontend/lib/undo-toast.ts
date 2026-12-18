import { toast } from "sonner";

import { labels } from "@/lib/labels";

/**
 * « … retiré » + « Annuler » pendant 6 secondes, sans fenêtre de confirmation (prompt 50,
 * blocs P et E, ADR 0150). Un seul message à la fois : le même identifiant remplace le
 * précédent, et la suppression d'avant reste faite.
 */
export const UNDO_TOAST_ID = "coges-undo";
export const UNDO_DURATION_MS = 6_000;

export function showUndo({ message, onUndo }: { message: string; onUndo: () => void }) {
  let used = false;
  // Style neutre (fond et texte du thème) : le vert de `richColors` n'atteint pas 4,5:1.
  toast(message, {
    id: UNDO_TOAST_ID,
    duration: UNDO_DURATION_MS,
    action: {
      label: labels.kit.undo,
      onClick: () => {
        // Un second appui (double clic) ne refait rien : la clé d'idempotence le couvre
        // aussi côté serveur.
        if (used) return;
        used = true;
        onUndo();
      },
    },
  });
}

/** Ferme le message (une nouvelle action, ou la page quittée). */
export function dismissUndo() {
  toast.dismiss(UNDO_TOAST_ID);
}

/** Remet un élément retiré à sa place d'origine (lignes tenues à l'écran, ADR 0150). */
export function insertAt<T>(list: readonly T[], index: number, item: T): T[] {
  const at = Math.min(Math.max(index, 0), list.length);
  return [...list.slice(0, at), item, ...list.slice(at)];
}
