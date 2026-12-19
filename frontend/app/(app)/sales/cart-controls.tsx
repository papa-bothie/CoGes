"use client";

import { Trash2 } from "lucide-react";

import { ToggleSwitch } from "@/components/kit/toggle-switch";
import { labels } from "@/lib/labels";

const t = labels.sales.editor;

/**
 * Corbeille du panier : l'icône seule, son nom pour le lecteur d'écran et la bulle au
 * survol, 48 px de côté (retouches du 19 décembre 2026, ADR 0150).
 */
export function CartClearButton({
  onClear,
  disabled,
}: {
  onClear: () => void;
  disabled: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClear}
      disabled={disabled}
      aria-label={t.clearCart}
      title={t.clearCart}
      className="inline-flex min-h-cible min-w-cible items-center justify-center rounded-touche text-danger-ink outline-none hover:bg-voile focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50"
    >
      <Trash2 className="size-5" aria-hidden />
    </button>
  );
}

/** Case « Avec TVA » de la vente et du devis : le libellé seul (ADR 0147, 0150). */
export function WithVatToggle({
  checked,
  disabled,
  onCheckedChange,
}: {
  checked: boolean;
  disabled?: boolean;
  onCheckedChange: (checked: boolean) => void;
}) {
  return (
    <ToggleSwitch
      label={labels.vat.withVat}
      checked={checked}
      disabled={disabled}
      onCheckedChange={onCheckedChange}
    />
  );
}
