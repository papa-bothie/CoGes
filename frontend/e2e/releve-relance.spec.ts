import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { E2E, loginThroughUi, managerApi, stockedProduct } from "./fixtures";

/**
 * Relevé de compte et relance WhatsApp (prompt 47, bloc A ; ADR 0143), à 360 px : le
 * relevé dit la facture, le règlement et ce qui reste ; la relance détaille la facture,
 * se note sur la fiche, et un client sans téléphone n'a pas de bouton.
 */
test.describe.configure({ timeout: 120_000 });
test.use({ viewport: { width: 360, height: 780 } });

async function login(page: Page) {
  await page.goto("/login");
  await loginThroughUi(page, E2E);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

async function checkPage(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(audit.violations).toEqual([]);
}

test("relevé, puis relance notée sur la fiche ; sans téléphone, pas de bouton", async ({
  page,
  request,
}) => {
  const client = await managerApi(request);
  const marker = crypto.randomUUID().slice(0, 6);
  const customer = (await client.post("/customers", {
    name: `Moussa Relevé ${marker}`,
    phone: "77 111 22 33",
    credit_limit: "1000000",
  })) as { id: string; name: string };
  const silent = (await client.post("/customers", {
    name: `Awa Sanstel ${marker}`,
    credit_limit: "1000000",
  })) as { id: string; name: string };
  const product = await stockedProduct(client, { stock: "50" });
  for (const who of [customer.id, silent.id]) {
    const sale = await client.post("/sales", { customer_id: who });
    await client.post(`/sales/${sale.id}/items`, {
      product_id: product.id,
      qty: "5",
      discount: "0",
    });
    await client.post(`/sales/${sale.id}/confirm`, { paid_amount: "0", method: "cash" });
  }
  await login(page);

  // Relevé : facture puis reste dû, exportable.
  await page.goto(`/customers/${customer.id}`);
  await page.getByRole("link", { name: "Relevé de compte" }).click();
  await expect(page).toHaveURL(/\/statement$/);
  const statement = page.getByRole("region", { name: `Relevé de compte de ${customer.name}` });
  await expect(statement.getByText(/^Facture n° \d+$/)).toBeVisible();
  await expect(statement.getByText(/^Reste dû au /)).toBeVisible();
  await expect(page.getByRole("button", { name: "Télécharger le PDF" })).toBeVisible();
  await checkPage(page);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Télécharger le PDF" }).click();
  expect((await download).suggestedFilename()).toMatch(/^Releve-.*\.pdf$/);

  // Relance : message détaillé, WhatsApp vers le bon numéro, relance notée.
  await page.getByRole("link", { name: "Retour à la fiche" }).click();
  await page.getByRole("button", { name: "Relancer sur WhatsApp" }).click();
  await expect(page.getByLabel("Message WhatsApp")).toHaveValue(
    /^Bonjour Moussa, il reste .+ : facture n° \d+ \(.+\)\. Merci\.$/,
  );
  const whatsapp = page.getByRole("link", { name: "Ouvrir WhatsApp" });
  await expect(whatsapp).toHaveAttribute("href", /^https:\/\/wa\.me\/221771112233\?text=/);
  await page.context().route("https://wa.me/**", (route) => route.fulfill({ body: "ok" }));
  const noted = page.waitForResponse(
    (response) => response.url().endsWith("/reminders") && response.status() === 201,
  );
  const popup = page.waitForEvent("popup");
  await whatsapp.click();
  await noted;
  await (await popup).close();
  await page.goto(`/customers/${customer.id}`);
  await expect(page.getByText(/^Relancé le /)).toBeVisible();
  await checkPage(page);

  // Sans téléphone : la liste le dit, la fiche n'a pas de bouton WhatsApp.
  await page.goto("/customers?filter=owing");
  await expect(
    page.getByRole("link", { name: `Relancer sur WhatsApp : ${customer.name}` }),
  ).toBeVisible();
  await page.goto(`/customers/${silent.id}?relancer=1`);
  await expect(page.getByText(/Pas de numéro de téléphone/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Ouvrir WhatsApp" })).toHaveCount(0);
});
