// Browser smoke test of the console against a running API (stub agent, lab mode).
// Starts a lab scenario, checks the approval card, approves, and waits for the incident to resolve.
// Usage: BASE_URL=http://127.0.0.1:8000 [SHOTS=dir] node e2e/smoke.mjs
import { chromium } from "playwright";

const base = process.env.BASE_URL ?? "http://127.0.0.1:8000";
const shots = process.env.SHOTS;
const browser = await chromium.launch();
const errors = [];
const step = (msg) => console.log(`  ✓ ${msg}`);

try {
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

  await page.goto(base);
  await page.getByText("Lab scenarios").waitFor();
  step("console loads in lab mode");

  await page.locator(".scenario-list li", { hasText: "payment-bad-deploy" }).getByRole("button", { name: "Start" }).click();
  await page.getByText("Approval needed").waitFor({ timeout: 20_000 });
  await page.locator(".fix code.call").waitFor();
  step("scenario started; agent asked for approval");
  if (shots) await page.screenshot({ path: `${shots}/approval.png`, fullPage: true });

  await page.getByRole("button", { name: "Reject" }).click();
  await page.getByText("Say why you’re rejecting it").waitFor();
  step("rejecting without a reason is refused");

  await page.getByPlaceholder("engineer").fill("e2e");
  await page.getByRole("button", { name: "Approve and run" }).click();
  await page.locator(".incident-head .pill-resolved").waitFor({ timeout: 20_000 });
  await page.getByText("Approved by e2e").first().waitFor();
  await page.getByText("Run finished: resolved").waitFor();
  step("approved; fix applied, verified and resolved");
  if (shots) await page.screenshot({ path: `${shots}/resolved.png`, fullPage: true });

  const phone = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await phone.goto(page.url());
  await phone.locator(".incident-head").waitFor();
  if (await phone.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)) {
    throw new Error("page scrolls sideways at phone width");
  }
  step("deep link works and fits a phone screen");

  if (errors.length) throw new Error(`browser errors:\n${errors.join("\n")}`);
  console.log("console smoke test passed");
} finally {
  await browser.close();
}
