import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWithClient } from "@/test/render";

import { SearchList } from "./search-list";

/** Le composant partagé des longues listes (prompt 50, bloc R, ADR 0150). */
const NAMES = ["Boissons", "Café et thé", "Épicerie", "Hygiène", "Riz et pâtes"];
const items = NAMES.map((name, index) => ({ id: `c${index}`, name }));

function local(onSelect = vi.fn(), inline = true) {
  renderWithClient(
    <SearchList
      inline={inline}
      label="Chercher une catégorie"
      items={items}
      itemText={(item) => item.name}
      itemKey={(item) => item.id}
      renderItem={(item) => item.name}
      onSelect={onSelect}
      selectedKey="c3"
    />,
  );
  return onSelect;
}

const options = () => screen.queryAllByRole("option").map((option) => option.textContent);

describe("SearchList", { timeout: 15_000 }, () => {
  it("cherche sans accent ni majuscule", async () => {
    local();
    const field = screen.getByRole("combobox", { name: "Chercher une catégorie" });
    await userEvent.type(field, "CAFE");
    expect(options()).toEqual(["Café et thé"]);
    await userEvent.clear(field);
    await userEvent.type(field, "epi");
    expect(options()).toEqual(["Épicerie"]);
  });

  it("dit « Aucun résultat. »", async () => {
    local();
    await userEvent.type(screen.getByRole("combobox"), "zzz");
    expect(options()).toEqual(["Aucun résultat."]);
  });

  it("clavier : flèches, Fin, Début, Entrée", async () => {
    const onSelect = local();
    const field = screen.getByRole("combobox");
    await userEvent.click(field);
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");
    expect(field.getAttribute("aria-activedescendant")).toMatch(/c2$/);
    await userEvent.keyboard("{End}");
    expect(field.getAttribute("aria-activedescendant")).toMatch(/c4$/);
    await userEvent.keyboard("{Home}{Enter}");
    expect(onSelect).toHaveBeenCalledWith(items[0]);
  });

  it("Échap vide la recherche en ligne, ferme la liste surgissante", async () => {
    local();
    const field = screen.getByRole("combobox");
    await userEvent.type(field, "riz{Escape}");
    expect(field).toHaveValue("");
    expect(options()).toHaveLength(5);
  });

  it("surgissante : fermée par Échap", async () => {
    local(vi.fn(), false);
    const field = screen.getByRole("combobox");
    await userEvent.click(field);
    expect(screen.getByRole("listbox", { name: "Chercher une catégorie" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(field).toHaveAttribute("aria-expanded", "false");
  });

  it("au-dessus d'une rangée de puces : résultats seulement pendant la frappe", async () => {
    renderWithClient(
      <SearchList
        inline
        resultsWhileTyping
        label="Chercher une catégorie"
        items={items}
        itemText={(item) => item.name}
        itemKey={(item) => item.id}
        renderItem={(item) => item.name}
        onSelect={vi.fn()}
      />,
    );
    const field = screen.getByRole("combobox", { name: "Chercher une catégorie" });
    expect(screen.queryByRole("listbox")).toBeNull();
    await userEvent.type(field, "riz");
    expect(options()).toEqual(["Riz et pâtes"]);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("le choix en cours est marqué", () => {
    local();
    expect(screen.getByRole("option", { name: "Hygiène" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("liste paginée : cherche sur le serveur avec le texte tapé", async () => {
    const search = vi.fn(async (text: string) =>
      text ? items.filter((item) => item.name.startsWith("R")) : items,
    );
    renderWithClient(
      <SearchList
        inline
        label="Chercher un fournisseur"
        queryKey={["test"]}
        search={search}
        itemKey={(item) => item.id}
        renderItem={(item) => item.name}
        onSelect={vi.fn()}
      />,
    );
    await screen.findByRole("option", { name: "Boissons" });
    await userEvent.type(screen.getByRole("combobox"), "r");
    await vi.waitFor(() => expect(options()).toEqual(["Riz et pâtes"]));
    expect(search).toHaveBeenLastCalledWith("r");
  });
});
