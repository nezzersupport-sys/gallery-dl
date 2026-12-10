import { chromium } from "playwright";
import fs from "node:fs";

const urls = (process.env.FACEBOOK_TEST_URLS || [
  "https://www.facebook.com/share/p/1N4RsMEnwo/",
  "https://www.facebook.com/share/p/1C2xXHgqkc/",
  "https://www.facebook.com/share/p/1AQdG3aCdb/"
].join("\n")).split(/\s+/).filter(Boolean);

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const output = { started_at: new Date().toISOString(), tests: [] };

for (const input of urls) {
  const context = await browser.newContext({
    viewport: { width: 1365, height: 900 },
    userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    locale: "en-US",
    javaScriptEnabled: true
  });
  const page = await context.newPage();
  const network = [];
  page.on("response", async response => {
    const url = response.url();
    if (!/(graphql|photo|story|permalink|ajax|api)/i.test(url)) return;
    const headers = response.headers();
    const entry = { url: url.slice(0, 1200), status: response.status(), content_type: headers["content-type"] || "" };
    try {
      if (/json|text|javascript/i.test(entry.content_type)) {
        const body = await response.text();
        entry.body_length = body.length;
        entry.body_excerpt = body.slice(0, 12000);
        entry.body_has_photo = /PhotoSetAttachment|__typename.{0,20}Photo|photo_uri|image_uri/i.test(body);
        entry.body_has_attached_story = /attached_story|original_content_id/i.test(body);
      }
    } catch (e) { entry.body_error = String(e).slice(0, 300); }
    if (network.length < 80) network.push(entry);
  });

  const test = { input, network, started_at: new Date().toISOString() };
  try {
    const response = await page.goto(input, { waitUntil: "domcontentloaded", timeout: 25000 });
    test.http_status = response?.status() ?? null;
    await page.waitForTimeout(8000);
    for (let i = 0; i < 3; i++) {
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await page.waitForTimeout(1000);
    }
    test.final_url = page.url();
    test.title = await page.title();
    test.dom = await page.evaluate(() => {
      const articles = [...document.querySelectorAll('[role="article"], article')];
      const summarize = root => {
        const imgs = [...root.querySelectorAll("img")].map(img => ({
          src: img.currentSrc || img.src || "",
          srcset: img.getAttribute("srcset") || "",
          alt: img.alt || "",
          width: img.naturalWidth || img.width || 0,
          height: img.naturalHeight || img.height || 0
        })).filter(x => x.src && (x.width >= 120 || x.height >= 120));
        return { text: (root.innerText || "").slice(0, 1400), image_count: imgs.length, images: imgs.slice(0, 35) };
      };
      const entries = performance.getEntriesByType("resource")
        .map(x => x.name).filter(x => /(graphql|photo|story|permalink|ajax|api)/i.test(x)).slice(0, 100);
      return {
        article_count: articles.length,
        articles: articles.slice(0, 12).map(summarize),
        page_images: summarize(document),
        resource_hints: entries,
        html_length: document.documentElement?.outerHTML?.length || 0,
        body_text: (document.body?.innerText || "").slice(0, 5000)
      };
    });
  } catch (e) {
    test.error = String(e);
    try { test.final_url = page.url(); test.title = await page.title(); } catch {}
  }
  test.finished_at = new Date().toISOString();
  output.tests.push(test);
  fs.mkdirSync("browser-probe-output", { recursive: true });
  fs.writeFileSync("browser-probe-output/facebook-browser-probe.partial.json", JSON.stringify(output, null, 2));
  await context.close();
}
await browser.close();
output.finished_at = new Date().toISOString();
fs.mkdirSync("browser-probe-output", { recursive: true });
fs.writeFileSync("browser-probe-output/facebook-browser-probe.json", JSON.stringify(output, null, 2));
console.log(JSON.stringify(output.tests.map(t => ({
  input: t.input, final_url: t.final_url, title: t.title,
  articles: t.dom?.article_count, page_images: t.dom?.page_images?.image_count,
  network: t.network?.length, error: t.error
})), null, 2));
