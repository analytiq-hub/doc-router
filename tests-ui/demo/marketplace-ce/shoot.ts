/**
 * Screenshots for the DocRouter Community Edition AWS Marketplace listing.
 *
 * Drives the real UI (uv run dev: Vite :5173, FastAPI :8000) in the `insurance` team of the Datos demo
 * (tests-ui/demo/datos-2026/steps.yaml) and saves full-window PNGs into out/:
 *   01-documents.png         document list
 *   02-config-agent.png      the chat agent building a tag, schema and prompt, then running it
 *   03-extraction-review.png the extracted fields on the document, next to the PDF
 *   04-schema-editor.png     the schema the agent created
 *   05-prompts.png           the versioned prompt list
 *   06-workflow.png          the workflow editor (the demo flow in the `test` team)
 *
 * Start from the demo's starting state (python tests-ui/demo/datos-2026/reset.py): the agent step
 * creates the tag, schema and prompt, and uses a few SPU credits. Credentials: DEMO_EMAIL /
 * DEMO_PASSWORD in tests-ui/demo/datos-2026/.env.
 *
 *   cd tests-ui/demo/marketplace-ce && node shoot.ts [--skip-agent]
 *
 * --skip-agent reuses the agent conversation saved by an earlier run. Copy the results to
 * docrouter.github.io/_brand/products/docrouter-community-edition/screenshots/.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer';
import type { ElementHandle, Page } from 'puppeteer';
import yaml from 'js-yaml';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEMO = path.resolve(HERE, '../datos-2026');
const OUT = path.join(HERE, 'out');
const cfg = (yaml.load(fs.readFileSync(path.join(DEMO, 'steps.yaml'), 'utf8')) as any).config;
const ins = cfg.insurance;
const BASE = cfg.base_url as string;
const API = cfg.api_url as string;
const SKIP_AGENT = process.argv.includes('--skip-agent');
const VIEWPORT = { width: 1600, height: 1000 };

const AGENT_REQUEST =
  "Create a tag, schema and prompt to process first notice of loss documents for any line of business, " +
  "then run it on this document. Keep the document's existing tags. The LLM should be the newest Gemini Flash.";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const log = (...a: unknown[]) => console.log(new Date().toISOString().slice(11, 19), ...a);

function env(): Record<string, string> {
  const out: Record<string, string> = {};
  const f = path.join(DEMO, '.env');
  for (const line of fs.existsSync(f) ? fs.readFileSync(f, 'utf8').split('\n') : []) {
    const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$/);
    if (m) out[m[1]] = m[2].replace(/^["']|["']$/g, '');
  }
  if (!out.DEMO_EMAIL || !out.DEMO_PASSWORD) throw new Error(`DEMO_EMAIL / DEMO_PASSWORD missing in ${f}`);
  return out;
}

function chrome(): string | undefined {
  return [
    process.env.PUPPETEER_EXECUTABLE_PATH,
    (() => { try { return puppeteer.executablePath(); } catch { return undefined; } })(),
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ].find((p): p is string => typeof p === 'string' && fs.existsSync(p));
}

async function byText(page: Page, selector: string, text: string, exact = true, timeout = 20000): Promise<ElementHandle<Element>> {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const hits: ElementHandle<Element>[] = [];
    for (const h of await page.$$(selector)) {
      const ok = await h.evaluate((el, t, ex) => {
        const e = el as HTMLElement;
        if (!e.offsetParent && getComputedStyle(e).position !== 'fixed') return false;
        const s = (e.innerText || e.textContent || '').trim();
        return ex ? s === t : s.includes(t);
      }, text, exact);
      if (ok) hits.push(h);
    }
    if (hits.length) return hits[hits.length - 1]; // innermost match comes last
    await sleep(250);
  }
  throw new Error(`No visible ${selector} with text "${text}"`);
}

async function api(page: Page, pathname: string): Promise<any> {
  return page.evaluate(async (url: string) => {
    const r = await fetch(url, { credentials: 'include' });
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return r.json();
  }, `${API}${pathname}`);
}

async function shot(page: Page, name: string) {
  await sleep(1200);
  await page.screenshot({ path: path.join(OUT, name) });
  log('saved', name);
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const e = env();
  const browser = await puppeteer.launch({
    executablePath: chrome(), headless: true, defaultViewport: VIEWPORT,
    args: [`--window-size=${VIEWPORT.width},${VIEWPORT.height}`],
  });
  const page = (await browser.pages())[0] ?? (await browser.newPage());
  page.setDefaultTimeout(30000);
  try {
    await page.goto(`${BASE}/auth/signin`, { waitUntil: 'networkidle0' });
    await page.type('#email', e.DEMO_EMAIL);
    await page.type('#password', e.DEMO_PASSWORD);
    await Promise.all([page.waitForNavigation({ waitUntil: 'networkidle0' }), page.click('button[type=submit]')]);
    if (page.url().includes('/auth/signin')) throw new Error('Login failed');

    // 1. Document list
    await page.goto(`${BASE}/teams/${ins.team_id}/docs`, { waitUntil: 'networkidle0' });
    await page.waitForFunction(() => document.body.innerText.includes('01_first_notice_of_loss.pdf'));
    await shot(page, '01-documents.png');

    // 2. The chat agent builds the pipeline on the home FNOL
    const docUrl = `${BASE}/teams/${ins.team_id}/docs/${ins.home_fnol_doc_id}`;
    await page.goto(docUrl, { waitUntil: 'networkidle0' });
    await page.evaluate((o: string, d: string, t: string[]) => {
      localStorage.setItem(`agent-auto-approved-tools-${o}-${d}`, JSON.stringify(t));
    }, ins.team_id, ins.home_fnol_doc_id, ins.agent_preapproved_tools);
    await page.reload({ waitUntil: 'networkidle0' });
    await page.waitForSelector('canvas', { visible: true });
    await (await byText(page, '[role=tab]', 'Chat')).click();
    if (!SKIP_AGENT) {
      const box = await page.waitForSelector('textarea[placeholder="Message the agent…"]', { visible: true });
      await box!.type(AGENT_REQUEST, { delay: 5 });
      await page.keyboard.press('Enter');
      log('agent running…');
      await page.waitForSelector('button[title="Stop"]', { timeout: 15000 }).catch(() => {});
      const deadline = Date.now() + 300_000;
      while (await page.$('button[title="Stop"]')) {
        const approve = await page.$('xpath///button[normalize-space(.)="Approve"]');
        if (approve) await approve.click();
        if (Date.now() > deadline) throw new Error('Agent did not finish in time');
        await sleep(1000);
      }
      log('agent done');
    } else {
      // Reopen the saved agent conversation from the history menu.
      await (await page.waitForSelector('button[title="Conversation history"]', { visible: true }))!.click();
      await (await byText(page, 'button, [role=menuitem], li, div', 'Create a tag, schema', false)).click();
      await page.waitForFunction(() => document.body.innerText.includes('Extraction Results') || document.body.innerText.includes('Prompt'), { timeout: 20000 });
    }
    // Scroll the chat panel only (not the PDF), so the agent's summary of what it built is in view.
    await page.evaluate(() => {
      const panel = document.querySelector('textarea[placeholder="Message the agent…"]')?.closest('[role=tabpanel]');
      panel?.querySelectorAll('*').forEach((n) => {
        const el = n as HTMLElement;
        if (el.scrollHeight > el.clientHeight + 20 && /(auto|scroll)/.test(getComputedStyle(el).overflowY)) el.scrollTop = el.scrollHeight;
      });
    });
    await shot(page, '02-config-agent.png');

    // 3. Extracted fields next to the document (reload: the PDF opens on page 1)
    await page.reload({ waitUntil: 'networkidle0' });
    await page.waitForSelector('canvas', { visible: true });
    await (await byText(page, '[role=tab]', 'Extraction')).click();
    await sleep(1500);
    const preview = await byText(page, '[role=tabpanel] *', 'claim_number:', false, 30000).catch(() => null);
    if (preview) { await preview.click(); await sleep(1500); }
    await shot(page, '03-extraction-review.png');

    // 4. Schema editor (the schema the agent created)
    const schemas = (await api(page, `/v0/teams/${ins.team_id}/schemas?limit=100`)).schemas as { schema_id: string; name: string }[];
    if (!schemas.length) throw new Error('No schema in the team; did the agent step run?');
    await page.goto(`${BASE}/teams/${ins.team_id}/schemas/by-id/${schemas[0].schema_id}`, { waitUntil: 'networkidle0' });
    await sleep(2000);
    await shot(page, '04-schema-editor.png');

    // 5. Versioned prompts
    await page.goto(`${BASE}/teams/${ins.team_id}/prompts`, { waitUntil: 'networkidle0' });
    await sleep(1500);
    await shot(page, '05-prompts.png');

    // 6. Workflow editor: the demo's "Surgery schedule" flow in the `test` team
    await page.goto(`${BASE}/teams/${cfg.test.team_id}/flows/${cfg.test.surgery_flow_id}`, { waitUntil: 'networkidle0' });
    await page.waitForSelector('.react-flow__node', { visible: true, timeout: 30000 });
    await sleep(2000);
    await shot(page, '06-workflow.png');
  } finally {
    await browser.close();
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
