import { test, expect } from "@playwright/test";
test("reopen an existing session, clear a material blocker, accept the reviewed PDF and amend", async ({
  page,
}) => {
  await page.goto("http://127.0.0.1:4174/#projects");
  await page.getByRole("button", { name: /Reservation fixture/ }).click();
  await page.getByLabel("Confirming engineer").fill("Review engineer");
  await page.getByRole("checkbox").check();
  await page
    .getByRole("button", { name: "Confirm & generate forecast" })
    .click();
  await page.getByRole("button", { name: "Resolve engineering issue" }).click();
  await page
    .getByRole("combobox", { name: "Reserved", exact: true })
    .selectOption("true");
  await page.getByLabel("Reviewing engineer").fill("Review engineer");
  await page
    .getByLabel("Reason for change")
    .fill("Supplier confirmed the reservation");
  await page
    .getByRole("button", { name: "Apply corrections and recheck" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Accept reviewed forecast" }),
  ).toBeVisible();
  await page.getByLabel("Accepting engineer").fill("Review engineer");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Accept this PDF" }).click();
  await expect(page.getByText(/accepted by Review engineer/)).toBeVisible();
  await page.getByRole("button", { name: "Amend accepted forecast" }).click();
  await page
    .getByRole("combobox", { name: "Complexity", exact: true })
    .selectOption("standard");
  await page.getByLabel("Reviewing engineer").fill("Review engineer");
  await page
    .getByLabel("Reason for change")
    .fill("Updated complexity after review");
  await page.getByRole("button", { name: "Update forecast" }).click();
  await expect(page.getByLabel("Report revision")).toHaveValue("4");
  await expect(
    page.getByRole("heading", { name: "Accept reviewed forecast" }),
  ).toBeVisible();
});
