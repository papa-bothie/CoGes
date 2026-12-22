"use client";

import { ExpenseForm } from "@/components/finance/expense-form";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { labels } from "@/lib/labels";

/**
 * « Nouvelle dépense » en fenêtre, depuis « Toutes les dépenses » : le même formulaire que
 * l'écran Dépenses (prompt 51, bloc D, ADR 0151), sans brouillon. La fenêtre reste
 * ouverte après l'envoi pour enchaîner ; le message dit ce qui vient d'être enregistré.
 */
export function ExpenseDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{labels.finance.expenses.formTitle}</DialogTitle>
        </DialogHeader>
        {open && <ExpenseForm />}
      </DialogContent>
    </Dialog>
  );
}
