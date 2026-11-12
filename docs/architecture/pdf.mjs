// Renders docs/OnCall-Copilot-Architecture.pdf from dist/print.html (run build.mjs first).
//   node docs/architecture/pdf.mjs      (needs Playwright with Chromium available)
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const here = dirname(fileURLToPath(import.meta.url));

const browser = await chromium.launch();
const page = await browser.newPage();
await page.emulateMedia({ colorScheme: "light", media: "print" });
await page.goto("file://" + join(here, "dist", "print.html"), { waitUntil: "load" });
await page.waitForTimeout(300);
await page.pdf({
  path: join(here, "..", "OnCall-Copilot-Architecture.pdf"),
  format: "A4", printBackground: true, preferCSSPageSize: true, displayHeaderFooter: true,
  headerTemplate: "<div></div>",
  footerTemplate: '<div style="font-family:Inter,Arial;font-size:8px;color:#55626E;width:100%;padding:0 14mm;display:flex;justify-content:space-between"><span>OnCall Copilot · Architecture v0.2</span><span><span class=pageNumber></span> / <span class=totalPages></span></span></div>',
});
await browser.close();
console.log("wrote docs/OnCall-Copilot-Architecture.pdf");
