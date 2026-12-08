import { test, expect } from "@playwright/test";
import { resolve } from "node:path";
test("AA upload, signed confirmation, reforecast, earlier PDF and durable reopen", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page
    .getByLabel("Choose AA PDF")
    .setInputFiles(resolve("../examples/north-valley-synthetic-aa.pdf"));
  await expect(
    page.getByText(/110 total structures on the circuit/),
  ).toBeVisible();
  await expect(page.getByLabel("Locations affected")).toHaveValue("42");
  await page.getByLabel("Confirming engineer").fill("Browser engineer");
  await page.getByRole("checkbox").check();
  await page
    .getByRole("button", { name: "Confirm & generate forecast" })
    .click();
  await expect(page.locator(".metrics").getByText("504", { exact: true })).toBeVisible();
  const sid = page.url().split("/").pop()!;
  const report = (r: number) =>
    "/api/sessions/" + sid + "/reports/" + r + "/pdf";
  const original = await (await request.get(report(2))).body();
  expect(original.subarray(0, 5).toString()).toBe("%PDF-");
  await page.getByRole("button", { name: "Edit forecast inputs" }).click();
  await page
    .getByRole("combobox", { name: "Work type", exact: true })
    .selectOption("distribution");
  await page.getByLabel("Reviewing engineer").fill("Browser engineer");
  await page
    .getByLabel("Reason for change")
    .fill("Distribution work confirmed");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Update forecast" }).click();
  await expect(page.locator(".metrics").getByText("672", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.locator(".metrics").getByText("672", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "My Projects" }).click();
  await page
    .getByRole("button", { name: /North Valley/ })
    .first()
    .click();
  await page.getByLabel("Report revision").selectOption("2");
  await expect(page.locator(".metrics").getByText("504", { exact: true })).toBeVisible();
  expect(await (await request.get(report(2))).body()).toEqual(original);
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download PDF" }).click();
  expect((await download).suggestedFilename()).toBe("forecast-r2.pdf");
});
test("manual project, real variable count, revalidation and invalid upload", async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/");
  await page
    .getByLabel("Choose AA PDF")
    .setInputFiles({
      name: "bad.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("invalid"),
    });
  await expect(page.getByRole("alert")).toContainText("valid PDF");
  await page
    .getByRole("button", { name: /Enter project information manually/ })
    .click();
  await page.getByLabel("Project name").fill("West Ridge");
  await page.getByRole("button", { name: "Continue to confirmation" }).click();
  await page.getByLabel("Locations affected").fill("9");
  await page.getByLabel("Construction start date").fill("2027-04-01");
  await page.getByLabel("Confirming engineer").fill("Manual reviewer");
  await page.getByRole("checkbox").check();
  await page
    .getByRole("button", { name: "Confirm & generate forecast" })
    .click();
  await expect(page.locator(".metrics").getByText("108", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Edit forecast inputs" }).click();
  await page.getByLabel("Reviewing engineer").fill("Manual reviewer");
  await page.getByLabel("Reason for change").fill("Verify current inputs");
  await page.getByRole("button", { name: "Revalidate current inputs" }).click();
  await expect(page.getByLabel("Report revision")).toHaveValue("3");
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(375);
});
