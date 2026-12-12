import { chromium } from "playwright";
import fs from "node:fs";

const keywords = (process.env.SEARCH_KEYWORDS || process.env.SEARCH_KEYWORD || "Wireless earbuds with active noise cancellation, long battery life, clear microphone, and comfortable fit for sports\nWireless earbuds with active noise cancellation, short battery life, clear microphone, and comfortable fit for sports\nWireless earbuds with active noise cancellation, long battery life, clear microphone, and comfortable fit for office use")
  .split(/\r?\n/).map(x => x.trim()).filter(Boolean);
const inputUrls = (process.env.TEST_URLS || "").split(/\s+/).filter(Boolean);
const urls = inputUrls.length ? inputUrls : keywords.map(keyword =>
  "https://www.aliexpress.com/wholesale?SearchText=" + encodeURIComponent(keyword)
);

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const output = { site: "AliExpress", keywords, started_at: new Date().toISOString(), tests: [] };

for (const input of urls) {
  const contextOptions = {
    viewport: { width: 1365, height: 900 },
    userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    locale: "en-US",
    javaScriptEnabled: true
  };
  if (process.env.ALIEXPRESS_STORAGE_STATE_BASE64) {
    const statePath = "/tmp/aliexpress-storage-state.json";
    fs.writeFileSync(statePath, Buffer.from(process.env.ALIEXPRESS_STORAGE_STATE_BASE64, "base64"));
    contextOptions.storageState = statePath;
  }

  const context = await browser.newContext(contextOptions);
  const page = await context.newPage();
  const network = [];
  page.on("response", async response => {
    const url = response.url();
    if (!/(aliexpress|graphql|mtop|search|product|item)/i.test(url)) return;
    const headers = await response.allHeaders().catch(() => ({}));
    const entry = { url: url.slice(0, 1400), status: response.status(), content_type: headers["content-type"] || "" };
    try {
      if (/json|text|javascript/i.test(entry.content_type)) {
        const body = await response.text();
        entry.body_length = body.length;
        entry.body_excerpt = body.slice(0, 5000);
      }
    } catch (e) { entry.body_error = String(e).slice(0, 250); }
    if (network.length < 100) network.push(entry);
  });

  const test = { input, keyword: new URL(input).searchParams.get("SearchText") || null, network, started_at: new Date().toISOString() };
  try {
    const response = await page.goto(input, { waitUntil: "domcontentloaded", timeout: 60000 });
    test.http_status = response?.status() ?? null;
    await page.waitForTimeout(12000);
    test.final_url = page.url();
    test.title = await page.title();
    test.dom = await page.evaluate(() => {
      const selectors = ['[class*="search-item"]', '[class*="product-card"]', '[data-product-id]', 'a[href*="/item/"]'];
      const nodes = [...new Set(selectors.flatMap(s => [...document.querySelectorAll(s)]))];
      const products = nodes.map(node => {
        const root = node.closest('a[href*="/item/"]') || node;
        const imgs = [...root.querySelectorAll("img")].map(img => ({
          src: img.currentSrc || img.src || img.getAttribute("data-src") || "",
          alt: img.alt || "", width: img.naturalWidth || img.width || 0, height: img.naturalHeight || img.height || 0
        })).filter(x => x.src);
        return {
          text: (root.innerText || "").trim().slice(0, 1200),
          href: root.href || root.querySelector('a[href*="/item/"]')?.href || "",
          images: imgs.slice(0, 5)
        };
      }).filter(p => p.text || p.href || p.images.length).slice(0, 80);
      const images = [...document.querySelectorAll("img")].map(img => ({
        src: img.currentSrc || img.src || img.getAttribute("data-src") || "",
        alt: img.alt || "", width: img.naturalWidth || img.width || 0, height: img.naturalHeight || img.height || 0
      })).filter(x => x.src && (x.width >= 100 || x.height >= 100)).slice(0, 100);
      return {
        product_candidate_count: products.length, products, image_count: images.length, images,
        body_text: (document.body?.innerText || "").slice(0, 10000),
        html_length: document.documentElement?.outerHTML?.length || 0
      };
    });
  } catch (e) {
    test.error = String(e);
    try { test.final_url = page.url(); test.title = await page.title(); } catch {}
  }
  test.finished_at = new Date().toISOString();
  output.tests.push(test);
  fs.mkdirSync("browser-probe-output", { recursive: true });
  fs.writeFileSync("browser-probe-output/aliexpress-browser.partial.json", JSON.stringify(output, null, 2));
  await context.close();
}
await browser.close();
output.finished_at = new Date().toISOString();
fs.mkdirSync("browser-probe-output", { recursive: true });
fs.writeFileSync("browser-probe-output/aliexpress-browser.json", JSON.stringify(output, null, 2));
console.log(JSON.stringify(output.tests.map(t => ({
  keyword: t.keyword, input: t.input, final_url: t.final_url, title: t.title,
  products: t.dom?.product_candidate_count, images: t.dom?.image_count,
  network: t.network?.length, error: t.error
})), null, 2));
