// Post-deploy smoke of the live Pages site (ui-spec §14.3, T8.5 S4; R13 P5.5, UI13-05, UI13-09, UI13-17). Read-only.
// Run by docs.yml job `post-deploy-smoke` with playwright.deployed.config.ts. Env:
//   BASE_URL            site URL incl. base path, no trailing slash (https://dheena18.github.io/pruefstand)
//   EXPECTED_BUILD_ID   <workflow_run.head_sha>-<workflow_run.id>; step 0 polls build-id.txt until it matches
//   BUILD_ID_TIMEOUT_S  poll timeout (default 600); on timeout: "Pages still serves an older build"
//   PLACEHOLDER=1       placeholder deploy: only build-id.txt, `/` and `/docs/`
//   NOCACHE             cache-busting value (docs.yml: <run_id>-<attempt>); every request we make carries it
// Local run: assemble a site with scripts/deploy/assemble_pages_site.sh, serve it with
// `scripts/dashboard/serve_under_base.sh <site> /pruefstand <tmp> 4176`, then BASE_URL=http://localhost:4176/pruefstand.
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { axe, csp, footer, prepare } from "./checks";

const BASE_URL = (process.env["BASE_URL"] ?? "").replace(/\/+$/, "");
const EXPECTED = process.env["EXPECTED_BUILD_ID"] ?? "";
const TIMEOUT_S = Number(process.env["BUILD_ID_TIMEOUT_S"] ?? "600");
const PLACEHOLDER = process.env["PLACEHOLDER"] === "1";
const NOCACHE = process.env["NOCACHE"] ?? String(Date.now());
const BASE_PATH = new URL(`${BASE_URL || "http://invalid"}/`).pathname.replace(/\/$/, "");
const SUMMARY_DIR = path.join(process.cwd(), "test-results-deployed");
const GATED = new Set(["pass", "warn", "fail"]);
const MAX_PROBES = 20;

/** Every URL this spec requests (pages and files); each must carry the cache-busting query. */
const requested: string[] = [];
const summary: string[] = [];

function url(rel: string): string {
  const full = `${BASE_URL}/${rel.replace(/^\/+/, "")}`;
  const out = `${full}${full.includes("?") ? "&" : "?"}nocache=${encodeURIComponent(NOCACHE)}`;
  requested.push(out);
  return out;
}

async function getText(request: APIRequestContext, rel: string): Promise<[number, string]> {
  const res = await request.get(url(rel), { maxRedirects: 0, failOnStatusCode: false });
  return [res.status(), await res.text()];
}

async function page404Aware(page: Page, rel: string, is404 = false) {
  const { errors } = await prepare(page, "light");
  const response = await page.goto(url(rel));
  return { response, check: () => csp(page, response, errors, is404) };
}

interface IndexEntry {
  run_id: string;
  status: string | null;
  no_baseline: boolean;
  complete: boolean;
}

/** The first gated run whose cases and report.html are published (newest first), or null (UI13-17). */
async function firstCaseRun(request: APIRequestContext): Promise<string | null> {
  const [status, body] = await getText(request, "data/runs/index.json");
  expect(status, "data/runs/index.json").toBe(200);
  const runs = (JSON.parse(body) as { runs: IndexEntry[] }).runs;
  const gated = runs.filter((r) => r.complete && !r.no_baseline && GATED.has(r.status ?? ""));
  for (const run of gated.slice(0, MAX_PROBES)) {
    const [code] = await getText(request, `data/runs/${run.run_id}/report.html`);
    if (code === 200) return run.run_id;
  }
  return null;
}

test.describe.configure({ mode: "serial" });

test.beforeAll(() => {
  expect(BASE_URL, "BASE_URL is required").not.toBe("");
  expect(EXPECTED, "EXPECTED_BUILD_ID is required").not.toBe("");
});

test.afterAll(() => {
  const bad = requested.filter((u) => !new URL(u).searchParams.has("nocache"));
  mkdirSync(SUMMARY_DIR, { recursive: true });
  writeFileSync(
    path.join(SUMMARY_DIR, "summary.md"),
    [`### post-deploy-smoke`, "", ...summary, "", `Requests made: ${requested.length}`, ""].join(
      "\n",
    ),
  );
  expect(bad, "requests without the nocache query").toEqual([]);
});

test("step 0: Pages serves this build (build-id.txt)", async ({ request }) => {
  let last = "";
  await expect
    .poll(
      async () => {
        const [status, body] = await getText(request, "build-id.txt");
        last = status === 200 ? body.trim() : `HTTP ${status}`;
        return last;
      },
      {
        message: `Pages still serves an older build (expected ${EXPECTED})`,
        timeout: TIMEOUT_S * 1000,
        intervals: [Math.min(15_000, TIMEOUT_S * 500)],
      },
    )
    .toBe(EXPECTED);
  summary.push(`- build-id.txt matched: \`${last}\``);
});

test("root and docs home", async ({ page, request }) => {
  const [docsStatus] = await getText(request, "docs/");
  expect(docsStatus, "/docs/ status").toBe(200);
  if (PLACEHOLDER) {
    const [status, body] = await getText(request, "");
    expect(status).toBe(200);
    expect(body).toContain("Prüfstand");
    summary.push("- placeholder deploy: only `/` and `/docs/` checked");
    return;
  }
  await page.goto(url(""));
  // the root meta refresh goes to `de/` (relative; the browser drops our query there, the de/ test below adds it)
  await page.waitForURL((u) => u.pathname === `${BASE_PATH}/de/`);
  await expect(page.locator("html")).toHaveAttribute("lang", "de");
});

for (const locale of ["de", "en"] as const) {
  test(`runs list renders (${locale})`, async ({ page }) => {
    test.skip(PLACEHOLDER, "placeholder deploy");
    const { check } = await page404Aware(page, `${locale}/`);
    // L-POPULATED hydrates (data-hydrated); the empty list (L-EMPTY) is static
    await expect(page.locator("html")).toHaveAttribute("lang", locale);
    const populated = page.locator('[data-state="L-POPULATED"]');
    const empty = page.locator('[data-state="empty"]');
    await expect(populated.or(empty).first()).toBeVisible();
    await footer(page);
    await check();
    await axe(page);
  });
}

test("first gated case-published run: summary, cases and report.html", async ({
  page,
  request,
}) => {
  test.skip(PLACEHOLDER, "placeholder deploy");
  const runId = await firstCaseRun(request);
  if (runId === null) {
    const note = "no gated case-published run in the published index: run checks skipped (UI13-17)";
    test.info().annotations.push({ type: "skipped-run-checks", description: note });
    summary.push(`- ${note}`);
    return;
  }
  summary.push(`- run checked: \`${runId}\``);
  for (const rel of [`de/runs/${runId}/`, `de/runs/${runId}/cases/`]) {
    const { response, check } = await page404Aware(page, rel);
    expect(response?.status(), rel).toBe(200);
    // only query-driven pages (the cases list) set data-hydrated; the summary is static
    if (rel.endsWith("/cases/")) await expect(page.locator("main[data-hydrated]")).toBeVisible();
    await expect(page.locator("h1").first()).toBeVisible();
    await footer(page);
    await check();
    await axe(page);
  }
  const [status, body] = await getText(request, `data/runs/${runId}/report.html`);
  expect(status, "report.html").toBe(200);
  expect(body).toContain('http-equiv="Content-Security-Policy"');
});

test("licences page", async ({ page }) => {
  test.skip(PLACEHOLDER, "placeholder deploy");
  const { response, check } = await page404Aware(page, "de/licences/");
  expect(response?.status()).toBe(200);
  await expect(page.locator("h1").first()).toBeVisible();
  await footer(page);
  await check();
  await axe(page);
});

test("unknown path: 404 page with the docs link", async ({ page }) => {
  test.skip(PLACEHOLDER, "placeholder deploy");
  const { response, check } = await page404Aware(page, "de/runs/does-not-exist-smoke/", true);
  expect(response?.status()).toBe(404);
  await expect(page.getByRole("heading", { level: 1, name: "Seite nicht gefunden" })).toBeVisible();
  await expect(page.locator("a", { hasText: "Dokumentation" })).toHaveAttribute(
    "href",
    `${BASE_PATH}/docs/`,
  );
  await footer(page);
  await check();
  await axe(page);
});

test("BUILD.json is the deployed build", async ({ request }) => {
  test.skip(PLACEHOLDER, "placeholder deploy");
  const [status, body] = await getText(request, "BUILD.json");
  expect(status, "BUILD.json").toBe(200);
  const build = JSON.parse(body) as { data_sha: string; deploy_run_id: number; git_sha: string };
  expect(build.data_sha).toMatch(/^[0-9a-f]{40}$/);
  expect(EXPECTED.endsWith(`-${build.deploy_run_id}`), "BUILD.json deploy_run_id").toBe(true);
  summary.push(`- data_sha \`${build.data_sha}\`, deploy_run_id \`${build.deploy_run_id}\``);
});
