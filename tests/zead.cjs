const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const id = 3;
const url = process.argv[2] || "http://127.0.0.1:" + (9310 + id) + "/";
async function check(browser, width) {
  const page = await browser.newPage({
    viewport: { width, height: width === 390 ? 844 : 900 },
  });
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", (r) => {
    if (r.status() >= 400) errors.push(r.status() + new URL(r.url()).pathname);
  });
  await page.route("**/*", (route) => {
    const u = new URL(route.request().url());
    if (u.protocol.startsWith("http") && u.origin !== new URL(url).origin) {
      errors.push(u.hostname);
      return route.abort();
    }
    return route.continue();
  });
  await page.addInitScript(() => {
    document.addEventListener(
      "submit",
      (e) => {
        const f = e.target;
        if (f.querySelector("input[type=password]")) {
          const good =
            f.querySelector("input[type=email]").value ===
              "zeadtest@gmail.com" &&
            f.querySelector("input[type=password]").value === "12345";
          sessionStorage.setItem(
            "formCheck",
            (sessionStorage.formCheck || "") + (good ? "Y" : "N"),
          );
        }
      },
      true,
    );
  });
  const q = (s) => page.locator(s).first();
  const button = (name) =>
    page.getByRole("button", { name, exact: true }).first();
  const dest = q(
    id === 0
      ? "textarea"
      : id === 2
        ? "input[type=search]"
        : id === 6
          ? "#menu-link"
          : "#entry",
  );
  await page.goto(url);
  await button("zead").click();
  await dest.waitFor();
  assert.equal(await page.evaluate(() => sessionStorage.formCheck), "Y");
  if (id === 0) {
    await dest.fill("ما هي آخر توريدة؟");
    await dest.press("Enter");
    await page
      .getByText("ما هي آخر توريدة؟", { exact: true })
      .first()
      .waitFor();
  } else if (id === 2) {
    await dest.fill("الجامعة");
    await dest.press("Enter");
    await page.getByText("شخصيات الجامعة", { exact: true }).first().waitFor();
  } else if (id === 6) {
    await dest.click();
    await q("#menu-search-input").fill("Burger");
    await page
      .getByText("Classic Cheeseburger", { exact: true })
      .first()
      .waitFor();
    await page.goto(new URL("menu.html", url).href);
  } else {
    await q("#entry button").click();
    await q("article div").waitFor();
    if (id === 7) page.once("dialog", (d) => d.accept("85"));
    if (id !== 9) await q("article button").click();
    if (id === 1) await q("article button").click();
    if (id === 3) await q("input[placeholder]").fill("مزرعة");
    if (id === 9) await q("select").selectOption("high");
    await page
      .getByText(
        {
          1: "تم التسليم",
          3: "شمل التقييم 12 مزرعة",
          4: "1200 ج.م",
          5: "740 ج.م",
          7: "85 / 100",
          8: "مؤكد",
          9: "2",
        }[id],
        { exact: true },
      )
      .first()
      .waitFor();
  }
  await page.reload();
  await dest.waitFor();
  if (id === 0 && width === 390) await button("فتح القائمة").click();
  await button(id === 2 ? "Log out" : "تسجيل الخروج").click();
  await button("zead").waitFor();
  await q("input[type=email]").fill("zeadtest@gmail.com");
  await q("input[type=password]").fill("wrong123");
  await q("form button[type=submit]").click();
  await q("[role=alert],.state-message").filter({ hasText: /.+/ }).waitFor();
  await q("input[type=password]").fill("12345");
  await q("form button[type=submit]").click();
  await dest.waitFor();
  assert.equal(await page.evaluate(() => sessionStorage.formCheck), "YNY");
  assert.deepEqual(errors, []);
  console.log("PASS", browser.version(), width, page.url());
  await page.close();
}
(async () => {
  const browser = await chromium.launch();
  try {
    for (const w of [1440, 390]) await check(browser, w);
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
