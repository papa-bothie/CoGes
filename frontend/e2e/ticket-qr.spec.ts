import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * QR code sur le ticket (prompt 51, bloc Q, ADR 0151) : le gérant le règle dans
 * Réglages → Boutique, l'aperçu paraît, puis le ticket le porte au-dessus du message de
 * bas de ticket. 360 px, axe en clair et en sombre.
 */
test.describe.configure({ timeout: 120_000, mode: "serial" });

let saleId = "";

async function noViolation(page: Page) {
  await page.mouse.move(0, 0);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations, scheme).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: "light" });
}

test.beforeAll(async ({ request }) => {
  const client = await managerApi(request);
  const product = await stockedProduct(client, { stock: "5", price: "1000" });
  const sale = await client.post("/sales", {});
  await client.post(`/sales/${sale.id}/items`, { product_id: product.id, qty: "1" });
  await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "1000", method: "cash" });
  saleId = sale.id;
  const company = await client.get("/companies/me");
  await client.patch("/companies/me", {
    settings: { ...company.settings, receipt_qr: { kind: "none" } },
  });
});

test.afterAll(async ({ request }) => {
  const client = await managerApi(request);
  const company = await client.get("/companies/me");
  await client.patch("/companies/me", {
    settings: { ...company.settings, receipt_qr: { kind: "none" } },
  });
});

test("régler un QR code WhatsApp puis le voir sur le ticket, à 360 px", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });

  await page.goto("/settings");
  await page.getByRole("button", { name: "WhatsApp", exact: true }).click();
  const number = page.getByLabel("Numéro WhatsApp");
  await expect(number).toHaveValue("+221 ");
  await number.fill("+221 77 123 45 67");
  await page.getByLabel("Phrase sous le QR code").fill("Écrivez-nous sur WhatsApp");
  const preview = page.getByRole("img", { name: "QR code qui mène à https://wa.me/221771234567" });
  await expect(preview).toHaveAttribute("src", /^data:image\/png;base64,/);
  await noViolation(page);
  await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
  await expect(page.getByText("Réglages enregistrés.")).toBeVisible();

  await page.goto(`/sales/${saleId}/receipt?format=ticket`);
  const block = page.getByTestId("ticket-qr");
  const image = block.getByRole("img", { name: "QR code qui mène à https://wa.me/221771234567" });
  await expect(image).toHaveAttribute("src", /^data:image\/png;base64,/);
  await expect(block).toContainText("Écrivez-nous sur WhatsApp");
  const box = await image.boundingBox();
  // 25 mm ≈ 94 px à l'écran.
  expect(Math.abs(box!.width - 94.5)).toBeLessThan(3);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await noViolation(page);
});

test("un lien en http est refusé à l'écran", async ({ page }) => {
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  await page.goto("/settings");
  await page.getByRole("button", { name: /^Autre lien/ }).click();
  await page.getByLabel("Lien", { exact: true }).fill("http://exemple.sn");
  await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
  await expect(page.getByText("Collez un lien qui commence par https://.")).toBeVisible();
});
