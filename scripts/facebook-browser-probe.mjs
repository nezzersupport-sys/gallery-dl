import { chromium } from "playwright";
import fs from "node:fs";

const keyword = process.env.SEARCH_KEYWORD || "wireless earbuds";
const tests = [
  { kind: "best-seller", url: "https://www.aliexpress.com/w/wholesale-best-seller.html" },
  { kind: "search", url: "https://www.aliexpress.com/w/wholesale-wireless-earbuds.html?SearchText=" + encodeURIComponent(keyword) }
];

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const output = { site: "AliExpress", keyword, started_at: new Date().toISOString(), tests: [] };
fs.mkdirSync("browser-probe-output", { recursive: true });

for (const target of tests) {
  const contextOptions = {
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    userAgent: "Mozilla/5.0 (Linux; Android 15; SM-G9910) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    locale: "en-US",
    timezoneId: "America/Los_Angeles",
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
  const pageErrors = [];
  page.on("pageerror", error => pageErrors.push(String(error).slice(0, 500)));
  page.on("response", async response => {
    const url = response.url();
    if (!/(aliexpress|graphql|mtop|search|product|item)/i.test(url)) return;
    const headers = await response.allHeaders().catch(() => ({}));
    const entry = { url: url.slice(0, 1200), status: response.status(), content_type: headers["content-type"] || "" };
    try {
      if (/json|text/i.test(entry.content_type)) {
        const body = await response.text();
        entry.body_length = body.length;
        entry.body_excerpt = body.slice(0, 2500);
      }
    } catch (error) { entry.body_error = String(error).slice(0, 200); }
    if (network.length < 120) network.push(entry);
  });

  const test = { kind: target.kind, input: target.url, keyword: target.kind === "search" ? keyword : null, network, page_errors: pageErrors, started_at: new Date().toISOString() };
  try {
    const response = await page.goto(target.url, { waitUntil: "domcontentloaded", timeout: 60000 });
    test.http_status = response?.status() ?? null;
    await page.waitForTimeout(15000);
    test.final_url = page.url();
    test.title = await page.title();
    test.dom = await page.evaluate(() => {
      const anchors = [...document.querySelectorAll('a[href*="/item/"]')];
      const seen = new Set();
      const products = [];
      for (const anchor of anchors) {
        const href = anchor.href;
        if (!href || seen.has(href)) continue;
        seen.add(href);
        let root = anchor;
        for (let i = 0; i < 5 && root.parentElement; i++) {
          const candidate = root.parentElement;
          const text = (candidate.innerText || "").trim();
          if (text.length > 35 && text.length < 1800 && candidate.querySelector("img")) root = candidate;
          else break;
        }
        const imgs = [...root.querySelectorAll("img")].map(img => ({
          src: img.currentSrc || img.src || img.getAttribute("data-src") || img.getAttribute("data-lazy-src") || "",
          alt: img.alt || "", width: img.naturalWidth || img.width || 0, height: img.naturalHeight || img.height || 0
        })).filter(img => img.src).slice(0, 4);
        products.push({ href, text: (root.innerText || anchor.innerText || "").trim().slice(0, 1200), images: imgs });
        if (products.length >= 80) break;
      }
      const images = [...document.querySelectorAll("img")].map(img => ({
        src: img.currentSrc || img.src || img.getAttribute("data-src") || img.getAttribute("data-lazy-src") || "",
        alt: img.alt || "", width: img.naturalWidth || img.width || 0, height: img.naturalHeight || img.height || 0
      })).filter(img => img.src && (img.width >= 80 || img.height >= 80)).slice(0, 120);
      const text = (document.body?.innerText || "").slice(0, 12000);
      return {
        product_count: products.length, products, image_count: images.length, images,
        body_text: text, html_length: document.documentElement?.outerHTML?.length || 0,
        has_search_box: !!document.querySelector('input[type="search"], input[name*="SearchText"], input[placeholder*="Search"]')
      };
    });
    await page.screenshot({ path: `browser-probe-output/aliexpress-${target.kind}.png`, fullPage: false });
  } catch (error) {
    test.error = String(error);
    try { test.final_url = page.url(); test.title = await page.title(); } catch {}
    await page.screenshot({ path: `browser-probe-output/aliexpress-${target.kind}-error.png`, fullPage: false }).catch(() => {});
  }
  test.finished_at = new Date().toISOString();
  output.tests.push(test);
  fs.writeFileSync("browser-probe-output/aliexpress-browser.partial.json", JSON.stringify(output, null, 2));
  await context.close();
}
await browser.close();
output.finished_at = new Date().toISOString();
fs.writeFileSync("browser-probe-output/aliexpress-browser.json", JSON.stringify(output, null, 2));
console.log(JSON.stringify(output.tests.map(test => ({
  kind: test.kind, input: test.input, final_url: test.final_url, title: test.title,
  http_status: test.http_status, products: test.dom?.product_count, images: test.dom?.image_count,
  network_responses: test.network?.length, page_errors: test.page_errors?.length, error: test.error
})), null, 2));
