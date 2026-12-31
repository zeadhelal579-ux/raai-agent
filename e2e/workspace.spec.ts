// Checks the ordinary browser workflow and mobile RTL layout.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

async function signIn(page: Page) {
  await page.goto("/");
  await page.getByLabel("Launch code").fill(process.env.RAAI_E2E_SECRET ?? "");
  await page.getByRole("button", { name: "Open workspace" }).click();
  await expect(page.getByRole("heading", { name: "Ask about RAAI" })).toBeVisible();
}

test("import, approve, chat, open evidence and download", async ({ page }) => {
  const failed: string[] = [];
  page.on("pageerror", error => failed.push(error.message));
  await signIn(page);
  await page.getByRole("button", { name: "Add files", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Add files" });
  await dialog.getByLabel("Destination folder").selectOption({ label: "06-surveys-validation" });
  await dialog.locator("input[type=file]").setInputFiles({
    name: "pilot.txt", mimeType: "text/plain", buffer: Buffer.from("Validation included 12 farms in Ismailia."),
  });
  await dialog.getByRole("button", { name: "Import files" }).click();
  await dialog.getByRole("button", { name: "Open review" }).click();
  await expect(page.getByRole("heading", { name: "Review changes" })).toBeVisible();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: /Review selected/ }).click();
  await page.getByRole("button", { name: /Apply selected/ }).click();
  await expect(page.getByRole("status")).toContainText("Changes published");
  await page.getByRole("link", { name: "Chat", exact: true }).click();
  await page.getByLabel("Your message").fill("What did Validation include?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText("Validation included 12 farms in Ismailia.")).toBeVisible();
  await page.getByRole("button", { name: "1", exact: true }).click();
  const evidence = page.getByRole("dialog", { name: "Source evidence" });
  await expect(evidence.getByText("pilot.txt")).toBeVisible();
  await expect(evidence.getByText(/Lines 1/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(evidence).not.toBeVisible();
  await page.getByRole("button", { name: "Finalize" }).click();
  await expect(page.getByText("Ready to copy")).toBeVisible();
  await page.screenshot({ path: "test-results/chat-desktop.png" });
  const downloadEvent = page.waitForEvent("download");
  await page.getByRole("button", { name: "Markdown", exact: true }).click();
  expect((await downloadEvent).suggestedFilename()).toBe("RAAI.md");
  expect(failed).toEqual([]);
});

test("opens Arabic navigation without page overflow on a phone", async ({ page, context }) => {
  await context.clearCookies();
  await page.setViewportSize({ width: 375, height: 820 });
  await page.goto("/");
  await page.getByLabel("Launch code").fill(process.env.RAAI_E2E_SECRET ?? "");
  await page.getByRole("button", { name: "Open workspace" }).click();
  await page.getByRole("button", { name: "Navigation" }).click();
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByLabel("Interface language").selectOption("ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { name: "الإعدادات" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.screenshot({ path: "test-results/settings-rtl.png" });
  await page.setViewportSize({ width: 768, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(768);
  await page.getByLabel("لغة الواجهة").selectOption("en");
});

