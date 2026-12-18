/**
 * Texte ramené à ce qu'on cherche : sans accent, sans majuscule, espaces réduits. « Café »,
 * « CAFE » et « cafe » se valent (ADR 0150). Pour les listes courtes filtrées à l'écran ;
 * les listes paginées cherchent sur le serveur.
 */
export function foldText(value: string): string {
  return value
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
