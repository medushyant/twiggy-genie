// Use a new guest and a simulated order. No shared credentials are needed.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

async function check() {
  const browser = await chromium.launch();
  let unblock;
  const gate = new Promise((resolve) => {
    unblock = resolve;
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
    });
    page.setDefaultTimeout(15000);
    await page.goto(process.argv[2] || "http://127.0.0.1:8174/", {
      timeout: 90000,
    });
    await page.locator("#restaurants .photo").first().waitFor();
    await page.locator("#categories button").first().click();
    await page.locator("#restaurants button").first().click();
    await page.locator("#dishes button").first().click();
    await page.locator("#count").filter({ hasText: "1" }).waitFor();
    await page.locator("#preview").click();
    const yes = page.getByRole("button", { name: "Yes, place order" });
    await yes.waitFor();

    // Permit order updates over SSE while the post-checkout cart refresh is blocked.
    await page.route(
      "**/api/cart",
      async (route) => {
        await gate;
        await route.continue();
      },
      { times: 1 },
    );
    await yes.click();
    const cancel = page.getByRole("button", { name: "Cancel order" });
    await cancel.waitFor();
    assert(
      await cancel.isDisabled(),
      "An early tap could be discarded during cart refresh",
    );
    unblock();
    await cancel.click();
    await page
      .locator("#tracker")
      .filter({ hasText: /cancelled/i })
      .waitFor();
    assert.equal(await page.locator("#count").textContent(), "0");
    console.log(
      "Menu selection, preview, delayed cart refresh and cancellation passed",
    );
  } finally {
    unblock();
    await browser.close();
  }
}
check().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
