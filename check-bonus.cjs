// Each new page has an isolated guest session. No credentials or real orders.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const base = process.argv[2] || "http://127.0.0.1:8174/";
async function check() {
  const browser = await chromium.launch();
  const errors = [];
  try {
    const host = await browser.newPage();
    const guest = await browser.newPage({
      viewport: { width: 375, height: 812 },
    });
    for (const page of [host, guest]) {
      page.setDefaultTimeout(25000);
      page.on("pageerror", (e) => errors.push(e.message));
    }
    await host.goto(base, { timeout: 100000 });
    await host.locator("#restaurants button").first().waitFor();
    await host.click("#groupOpen");
    await host.click("#createGroup");
    await host.locator("#inviteUrl").waitFor();
    const invite = await host.inputValue("#inviteUrl");
    assert.equal(new URL(invite).origin, new URL(base).origin);
    assert.match(new URL(invite).hash, /^#join=[a-zA-Z0-9_-]{32}$/);
    await guest.goto(invite);
    const add = guest.locator("#portions .steps button:last-child").first();
    await add.waitFor();
    assert(await guest.locator("#mergeGroup").isHidden());
    await add.click();
    await guest
      .locator("#groupHint")
      .filter({ hasText: "1 contributing" })
      .waitFor();
    await host
      .locator("#groupHint")
      .filter({ hasText: "1 contributing" })
      .waitFor();
    assert.equal(await host.locator(".steps b").first().innerText(), "0");
    await host.locator(".steps button:last-child").first().click();
    await guest
      .locator("#groupHint")
      .filter({ hasText: "2 contributing" })
      .waitFor();
    await host.click("#mergeGroup");
    await host.getByRole("button", { name: "Yes, place order" }).click();
    await host.getByRole("button", { name: "Cancel order" }).click();
    await host
      .locator("#tracker")
      .filter({ hasText: /cancelled/i })
      .waitFor();
    await guest
      .locator("#groupError")
      .filter({ hasText: /closed/ })
      .waitFor();
    assert.equal(await guest.locator("#count").textContent(), "0");
    console.log(
      "Two browsers contributed. Host reviewed, placed and cancelled. Guest cart stayed empty.",
    );
    await guest.goto(base);
    await guest
      .locator("#chips button")
      .filter({ hasText: /weather/ })
      .click();
    const recommendation = guest
      .locator("#chat p")
      .filter({ hasText: /in Bengaluru.*(°C|weather unavailable)/ });
    await recommendation.waitFor();
    console.log("Recommendation:", await recommendation.innerText());
    if ((await recommendation.innerText()).includes("°C"))
      await guest.locator("#chat a").first().waitFor();
    // Test the browser event wiring without recording a microphone or playing audio.
    const voice = await browser.newPage({
      viewport: { width: 390, height: 844 },
    });
    voice.on("pageerror", (e) => errors.push(e.message));
    await voice.addInitScript(() => {
      window.SpeechRecognition = class {
        start() {
          this.onresult({
            results: [[{ transcript: "Teekha veg 300 ke andar" }]],
          });
          this.onend();
        }
      };
      window.speechSynthesis.speak = (u) => {
        window.lastSpoken = u.text;
      };
    });
    await voice.goto(base);
    await voice.click("#mic");
    assert.equal(await voice.inputValue("#prompt"), "Teekha veg 300 ke andar");
    assert.equal(await voice.locator("#chat p").count(), 0);
    await voice.getByRole("button", { name: "Send", exact: true }).click();
    await voice.waitForFunction(() =>
      window.lastSpoken?.includes("Haan ya nahi"),
    );
    await voice.fill("#prompt", "isko do kar do");
    await voice.press("#prompt", "Enter");
    await voice.locator("#sum").filter({ hasText: "₹228" }).waitFor();
    await voice.fill("#prompt", "nahi");
    await voice.press("#prompt", "Enter");
    await voice
      .locator("#chat p")
      .filter({ hasText: /Order nahi hua/ })
      .waitFor();
    console.log(
      "Simulated speech input and readback, Hinglish edit and decline passed.",
    );
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
check().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
