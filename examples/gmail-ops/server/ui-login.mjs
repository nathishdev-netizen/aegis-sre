// Logs in to the Destiin UI app once and saves the session (cookies and
// local storage) to a file. The browser the agents use loads that file, so
// they are signed in without ever seeing the password.
//
// Reads UI_URL, UI_EMAIL, UI_PASSWORD and UI_STATE from the environment
// (atandra-ui-login sets them from /etc/atandra/ui.env). Never prints the password.
import { chmodSync } from "node:fs";
import { chromium } from "playwright";

const { UI_URL, UI_EMAIL, UI_PASSWORD, UI_STATE } = process.env;
for (const [name, value] of Object.entries({ UI_URL, UI_EMAIL, UI_PASSWORD, UI_STATE })) {
  if (!value) {
    console.error(`ui-login: ${name} is not set`);
    process.exit(2);
  }
}

const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(UI_URL, { waitUntil: "networkidle", timeout: 60_000 });

  const email = page.locator('input[type="email"], input[autocomplete="username"]').first();
  const password = page.locator('input[type="password"]').first();
  await email.fill(UI_EMAIL);
  await password.fill(UI_PASSWORD);
  await password.press("Enter");

  // Signed in = the password field is gone.
  try {
    await page.waitForFunction(() => !document.querySelector('input[type="password"]'),
                               null, { timeout: 30_000 });
  } catch {
    const shot = `${process.env.HOME}/.atandra-browser/out/login-failed.png`;
    await page.screenshot({ path: shot, fullPage: true });
    const shown = (await page.locator('[role="alert"], .text-red-500, .error').allInnerTexts())
      .join(" | ").slice(0, 300);
    console.error(`ui-login: still on the sign-in page after 30s. Page says: ${shown || "(no error text)"}`);
    console.error(`ui-login: screenshot at ${shot}`);
    process.exit(1);
  }

  await page.waitForLoadState("networkidle").catch(() => {});
  await context.storageState({ path: UI_STATE });
  chmodSync(UI_STATE, 0o600);
  console.log(`ui-login: signed in, landed on ${new URL(page.url()).pathname}; session saved to ${UI_STATE}`);
} finally {
  await browser.close();
}
