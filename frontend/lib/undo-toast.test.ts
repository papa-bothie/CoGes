import { beforeEach, describe, expect, it, vi } from "vitest";

const calls = vi.hoisted(() => ({ success: vi.fn(), dismiss: vi.fn() }));
vi.mock("sonner", () => ({ toast: Object.assign(calls.success, { dismiss: calls.dismiss }) }));

import { insertAt, showUndo, UNDO_DURATION_MS, UNDO_TOAST_ID } from "./undo-toast";

beforeEach(() => {
  calls.success.mockClear();
});

describe("showUndo", () => {
  it("un seul message, 6 secondes, « Annuler » joué une fois", () => {
    const onUndo = vi.fn();
    showUndo({ message: "Article retiré", onUndo });
    showUndo({ message: "Panier vidé", onUndo });
    const [message, options] = calls.success.mock.calls.at(-1)!;
    expect(message).toBe("Panier vidé");
    expect(options.id).toBe(UNDO_TOAST_ID);
    expect(calls.success.mock.calls[0]![1].id).toBe(UNDO_TOAST_ID);
    expect(options.duration).toBe(UNDO_DURATION_MS);
    expect(options.action.label).toBe("Annuler");
    options.action.onClick();
    options.action.onClick();
    expect(onUndo).toHaveBeenCalledTimes(1);
  });
});

describe("insertAt", () => {
  it("remet l'élément à sa place, même si la liste a changé entre-temps", () => {
    expect(insertAt(["a", "c"], 1, "b")).toEqual(["a", "b", "c"]);
    expect(insertAt(["a"], 5, "z")).toEqual(["a", "z"]);
    expect(insertAt([], 0, "a")).toEqual(["a"]);
  });
});
