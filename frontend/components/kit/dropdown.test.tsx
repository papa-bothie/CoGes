import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PHONE_QUERY } from "@/hooks/use-is-phone";

import { Dropdown, DropdownAction, type DropdownOption } from "./dropdown";

/** La liste déroulante partagée (prompt 51, bloc L, ADR 0151). */
const UNITS: DropdownOption[] = [
  { value: "piece", label: "Pièce" },
  { value: "sac", label: "Sac" },
  { value: "kg", label: "Kg" },
];
const CATEGORIES: DropdownOption[] = [
  { value: "b", label: "Boissons" },
  { value: "j", label: "Jus", depth: 1, path: "Boissons › Jus" },
  { value: "c", label: "Café et thé" },
  { value: "e", label: "Épicerie" },
  { value: "h", label: "Hygiène" },
  { value: "r", label: "Riz et pâtes" },
  { value: "s", label: "Savons" },
  { value: "l", label: "Lait" },
];

function Harness({
  options,
  initial = null,
  onChange = () => {},
  ...rest
}: {
  options: DropdownOption[];
  initial?: string | null;
  onChange?: (value: string | null) => void;
  emptyOption?: string;
  variant?: "field" | "filter";
  footer?: (close: () => void) => React.ReactNode;
}) {
  const [value, setValue] = useState<string | null>(initial);
  return (
    <Dropdown
      label="Vendu par"
      value={value}
      options={options}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
      {...rest}
    />
  );
}

const shown = () => screen.queryAllByRole("option").map((option) => option.textContent);

function phone(matches: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: matches && query === PHONE_QUERY,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    })),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("Dropdown", { timeout: 15_000 }, () => {
  it("montre le choix dans son nom accessible, avec aria-expanded", async () => {
    render(<Harness options={UNITS} initial="sac" />);
    const button = screen.getByRole("button", { name: "Vendu par : Sac" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveTextContent("Sac");
    await userEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("listbox", { name: "Vendu par" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Sac" })).toHaveAttribute("aria-selected", "true");
  });

  it("choisit au clic et se referme", async () => {
    const onChange = vi.fn();
    render(<Harness options={UNITS} onChange={onChange} />);
    await userEvent.click(screen.getByRole("button", { name: "Vendu par" }));
    await userEvent.click(screen.getByRole("option", { name: "Kg" }));
    expect(onChange).toHaveBeenCalledWith("kg");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Vendu par : Kg" })).toBeInTheDocument();
  });

  it("au clavier : flèches, Entrée, première lettre et Échap", async () => {
    const onChange = vi.fn();
    render(<Harness options={UNITS} initial="piece" onChange={onChange} />);
    screen.getByRole("button", { name: "Vendu par : Pièce" }).focus();
    await userEvent.keyboard("{ArrowDown}");
    const list = screen.getByRole("listbox");
    expect(list).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(onChange).toHaveBeenLastCalledWith("sac");

    await userEvent.keyboard("{ArrowDown}");
    await userEvent.keyboard("k");
    const active = screen.getByRole("listbox").getAttribute("aria-activedescendant");
    expect(document.getElementById(active ?? "")).toHaveTextContent("Kg");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it("pas de recherche sous 8 choix", async () => {
    render(<Harness options={UNITS} />);
    await userEvent.click(screen.getByRole("button", { name: "Vendu par" }));
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("dès 8 choix, cherche sans accent ni majuscule, sur le chemin du parent", async () => {
    const onChange = vi.fn();
    render(<Harness options={CATEGORIES} emptyOption="Sans catégorie" onChange={onChange} />);
    await userEvent.click(screen.getByRole("button", { name: "Vendu par : Sans catégorie" }));
    expect(shown()[0]).toBe("Sans catégorie");
    const search = screen.getByRole("combobox");
    expect(search).toHaveFocus();
    await userEvent.type(search, "EPI");
    expect(shown()).toEqual(["Épicerie"]);
    await userEvent.clear(search);
    await userEvent.type(search, "boissons");
    expect(shown()).toEqual(["Boissons", "Boissons › Jus"]);
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(onChange).toHaveBeenCalledWith("j");
  });

  it("dit quand rien ne correspond", async () => {
    render(<Harness options={CATEGORIES} />);
    await userEvent.click(screen.getByRole("button", { name: "Vendu par" }));
    await userEvent.type(screen.getByRole("combobox"), "zzz");
    expect(screen.getByRole("status")).toHaveTextContent("Aucun choix ne correspond.");
  });

  it("garde « rien » comme choix (null)", async () => {
    const onChange = vi.fn();
    render(
      <Harness options={UNITS} initial="kg" emptyOption="Sans catégorie" onChange={onChange} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Vendu par : Kg" }));
    await userEvent.click(screen.getByRole("option", { name: "Sans catégorie" }));
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it("en filtre : pilule nommée et croix qui retire", async () => {
    const onChange = vi.fn();
    render(<Harness options={UNITS} initial="kg" variant="filter" onChange={onChange} />);
    await userEvent.click(screen.getByRole("button", { name: "Retirer le filtre Vendu par : Kg" }));
    expect(onChange).toHaveBeenCalledWith(null);
    expect(screen.getByRole("button", { name: "Vendu par" })).toBeInTheDocument();
  });

  it("une action sous la liste reçoit de quoi la fermer", async () => {
    const created = vi.fn();
    render(
      <Harness
        options={UNITS}
        footer={(close) => (
          <DropdownAction
            onClick={() => {
              created();
              close();
            }}
          >
            + Nouvelle catégorie
          </DropdownAction>
        )}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Vendu par" }));
    await userEvent.click(screen.getByRole("button", { name: "+ Nouvelle catégorie" }));
    expect(created).toHaveBeenCalled();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("sur téléphone, s'ouvre en panneau du bas à grandes lignes", async () => {
    phone(true);
    render(<Harness options={UNITS} />);
    await userEvent.click(screen.getByRole("button", { name: "Vendu par" }));
    const panel = screen.getByRole("dialog", { name: "Vendu par" });
    expect(panel).toHaveAttribute("data-side", "bottom");
    expect(screen.getByRole("option", { name: "Sac" })).toHaveClass("min-h-14");
  });
});
