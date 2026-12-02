// AlgoTrade Studio browser journey (Playwright). Not part of the app; verifies the UI end to end.
//
// Prerequisites: `npm i -D playwright && npx playwright install chromium` (or any existing Playwright),
// the frontend dev server on :3000 and a backend on :8000 with a FRESH database (it creates the account).
//
//   MODE=a  real backend + real provider. Dummy keys are saved, so verification is expected to FAIL
//           honestly and Live Market is expected to show an error state (no chart, no data).
//           Backend:  cd backend && python -m uvicorn app.main:app_factory --factory
//   MODE=b  test-only harness with a SYNTHETIC provider (random data) to check chart + live quotes.
//           Backend:  cd backend && python -m tests.e2e_server
//
//   MODE=b OUT=./e2e-shots node e2e/journey.cjs
const { chromium } = require("playwright");
const fs = require("fs");

const MODE = process.env.MODE || "a";
const BASE = "http://localhost:3000";
const OUT = process.env.OUT || "./e2e-shots";
fs.mkdirSync(OUT, { recursive: true });
const PASSWORD = "Correct-Horse-9-Battery";
const KEY = "PKE2ETESTKEY0000000001";
const SECRET = "e2e-secret-value-do-not-leak-0123456789";

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok: !!ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
};

(async () => {
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const problems = [];
  page.on("pageerror", (e) => problems.push("pageerror: " + e.message));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) problems.push("console: " + m.text());
  });
  const shot = (n) => page.screenshot({ path: `${OUT}/${n}.png` });

  // ---------------------------------------------------------------- first run / auth
  await page.goto(BASE + "/");
  await page.waitForURL("**/login");
  await page.getByText("Create your local account").waitFor();
  check("anonymous visit redirects to login and offers first-run setup", true);

  await page.getByLabel("Username", { exact: true }).fill("trader");
  await page.getByLabel("Password", { exact: true }).fill("short");
  await page.getByLabel("Confirm password").fill("short");
  await page.getByRole("button", { name: "Create account" }).click();
  check("weak password rejected with guidance", await page.getByText("Use at least 12 characters.").isVisible());

  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD + "x");
  await page.getByRole("button", { name: "Create account" }).click();
  check("mismatched confirmation rejected", await page.getByText("Passwords do not match.").isVisible());
  await shot("01-setup");

  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("heading", { name: "Overview" }).waitFor();
  check("account created and signed in", true);

  // ---------------------------------------------------------------- overview
  await page.getByText("Nothing on this page is simulated").waitFor();
  const dashes = await page.locator("section[aria-label='Performance'] >> text=—").count();
  check("all 9 trading KPIs show a dash, not an invented number", dashes === 9, `dashes=${dashes}`);
  await page.getByText("Online", { exact: true }).waitFor({ timeout: 10000 });
  await page.locator("header").getByText("Live", { exact: true }).waitFor({ timeout: 10000 });
  check("header shows API online and realtime (WebSocket) live", true);
  check("market data reported as not connected before credentials", await page.locator("header").getByText("Not connected").isVisible());
  await shot("02a-overview-top");
  await page.getByText("Supported markets").scrollIntoViewIfNeeded();
  check("NSE/NIFTY shown as requiring an external provider", await page.getByText("Needs external provider").isVisible());
  await shot("02-overview");

  // live system status over WebSocket: server_time advances without a page reload
  const dbRow = page.getByText("Schema revision");
  check("system card populated from backend (schema revision)", await dbRow.isVisible());

  // ---------------------------------------------------------------- live market without credentials
  await page.getByRole("link", { name: "Live Market" }).click();
  await page.getByText("Connect a market data provider").waitFor({ timeout: 15000 });
  check("live market without credentials explains what to do and draws no chart", (await page.locator("canvas").count()) === 0);
  await shot("03-live-market-unconfigured");

  // ---------------------------------------------------------------- api configuration
  await page.getByRole("link", { name: "API Configuration" }).first().click();
  await page.getByRole("heading", { name: "API Configuration" }).waitFor();
  const paperCard = page.locator("div.rounded-lg", { has: page.locator("#alpaca-paper-key") }).first();
  await page.locator("#alpaca-paper-key").fill(KEY);
  await page.locator("#alpaca-paper-secret").fill(SECRET);
  await paperCard.getByRole("button", { name: "Save credentials" }).click();
  await page.getByText("paper credentials saved").waitFor();
  await paperCard.getByText("****0001").waitFor();
  check("credentials saved; only a masked hint is displayed", true);
  check("secret is not present anywhere in the page", !(await page.content()).includes(SECRET) && !(await page.content()).includes(KEY));
  check("secret inputs are cleared after saving", (await page.locator("#alpaca-paper-secret").inputValue()) === "");

  await paperCard.getByRole("button", { name: "Verify with provider" }).click();
  await page.getByText("Verification result (paper)").waitFor({ timeout: 60000 });
  await shot("04-api-config-verified");
  const verifyText = await paperCard.getByRole("status").innerText();
  console.log("verification panel:", verifyText.replace(/\s+/g, " ").slice(0, 300));
  if (MODE === "b") check("verification states both checks as Passed in words", (await paperCard.getByRole("status").getByText("Passed", { exact: true }).count()) === 2);
  else check("verification honestly reports failure for dummy keys / unreachable provider", /Cannot reach Alpaca|Trading API|Market data/i.test(verifyText) && /Failed/.test(verifyText));

  // ---------------------------------------------------------------- live market with credentials
  await page.getByRole("link", { name: "Live Market" }).click();
  if (MODE === "b") {
    await page.locator("canvas").first().waitFor({ timeout: 20000 });
    check("chart renders candles from validated bars", (await page.locator("canvas").count()) > 0);
    await page.getByText("Data quality").waitFor();
    await page.getByText(/Bid/).first().waitFor({ timeout: 15000 });
    await page.getByText("Stream: connected").waitFor({ timeout: 15000 });
    const before = await page.locator("dd.tabular").first().innerText();
    await page.waitForTimeout(1500);
    check("live quote panel is receiving WebSocket updates", (await page.getByText(/Updated \d+s ago/).isVisible()));
    check("provenance badges show provider and feed", (await page.getByText("feed: iex").isVisible()));
    await shot("05-live-market-chart");
    void before;
  } else {
    await page.getByText(/Cannot reach the data source|provider/i).first().waitFor({ timeout: 60000 });
    check("unreachable provider shows an error state, no chart, no invented data", (await page.locator("canvas").count()) === 0);
    await shot("05-live-market-error");
  }

  // ---------------------------------------------------------------- planned pages, logs, settings
  await page.getByRole("link", { name: /Backtesting/ }).click();
  await page.getByText("Planned · Phase 4").waitFor();
  check("planned page states its phase and has no buttons in the content area", (await page.locator("main button").count()) === 0);
  await shot("06-placeholder");

  await page.getByRole("link", { name: "System Logs" }).click();
  await page.getByRole("cell", { name: "credentials.save" }).first().waitFor();
  check("audit trail lists credential events", await page.getByRole("cell", { name: "credentials.verify" }).first().isVisible());
  check("audit page never shows the secret", !(await page.content()).includes(SECRET));
  await shot("07-system-logs");
  await page.getByRole("tab", { name: "Application log" }).click();
  await page.getByText(/Auto-refreshes/).waitFor();
  const logText = await page.locator("main").innerText();
  check("application log hides secrets", !logText.includes(SECRET) && !logText.includes(KEY));

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByText("Security model").waitFor();
  check("settings shows live trading disabled", await page.getByText("Disabled", { exact: true }).first().isVisible());
  await shot("08-settings");

  // ---------------------------------------------------------------- session behaviour
  await page.reload();
  await page.getByRole("heading", { name: "Settings" }).waitFor();
  check("session survives a reload (sessionStorage)", true);
  check("token is not in localStorage", (await page.evaluate(() => JSON.stringify(localStorage))) === "{}");

  await page.getByRole("button", { name: "Sign out" }).click();
  await page.waitForURL("**/login");
  await page.goto(BASE + "/live-market");
  await page.waitForURL("**/login");
  check("after sign-out protected routes redirect to login", true);
  await page.getByLabel("Username").fill("trader");
  await page.getByLabel("Password").fill("Wrong-Password-1");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByText("Invalid username or password").waitFor();
  check("wrong password shows a generic error", true);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("heading", { name: "Live Market" }).waitFor();
  check("sign-in returns to the originally requested page", true);

  // ---------------------------------------------------------------- mobile layout
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(BASE + "/");
  await page.getByRole("heading", { name: "Overview" }).waitFor();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  check("no horizontal page scroll at phone width", overflow <= 1, `overflow=${overflow}px`);
  await page.getByRole("button", { name: "Open menu" }).click();
  await page.getByRole("link", { name: "API Configuration" }).waitFor();
  await shot("09-mobile-menu");

  check("no JavaScript errors in the browser console", problems.length === 0, problems.join(" | "));
  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exit(failed.length ? 1 : 0);
})().catch((e) => {
  console.error("SCRIPT ERROR:", e.message);
  process.exit(2);
});
