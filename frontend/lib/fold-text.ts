/**
 * Texte ramené à ce qu'on cherche : sans accent, œ et æ en deux lettres, sans majuscule,
 * espaces réduits. « Café », « CAFE » et « cafe » se valent, « coeur » trouve « Cœur »
 * (ADR 0150). Pour les listes courtes filtrées à l'écran ;
 * les listes paginées cherchent sur le serveur.
 */
export function foldText(value: string): string {
  return value
    .replace(/œ/g, "oe")
    .replace(/Œ/g, "OE")
    .replace(/æ/g, "ae")
    .replace(/Æ/g, "AE")
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim();
}

/** Chaque mot tapé apparaît dans le texte, accents et majuscules ignorés. */
export function matchesText(text: string, typed: string): boolean {
  const words = foldText(typed).split(" ").filter(Boolean);
  if (words.length === 0) return true;
  const haystack = foldText(text);
  return words.every((word) => haystack.includes(word));
}
