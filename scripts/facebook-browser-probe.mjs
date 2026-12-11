import { chromium } from "playwright";
import fs from "node:fs";

const urls = (process.env.TEST_URLS || process.env.PINTEREST_TEST_URLS || process.env.FACEBOOK_TEST_URLS || [
  "https://pin.it/3sPknWjrM"
].join("\n")).split(/\\s+/).filter(Boolean);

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
    if (!/(graphql|photo|story|permalink|ajax|api|pinterest|pinimg|\\.m3u8|\\.mp4|\\.m4s)/i.test(url)) return;
    const headers = await response.allHeaders().catch(() => ({}));
    const entry = { url: url.slice(0, 1800), status: response.status(), content_type: headers["content-type"] || "" };
    try {
      if (/json|text|javascript|mpegurl|vnd.apple/i.test(entry.content_type)) {
        const body = await response.text();
        entry.body_length = body.length;
        entry.body_excerpt = body.slice(0, 12000);
        entry.body_has_photo = /PhotoSetAttachment|__typename.{0,20}Photo|photo_uri|image_uri/i.test(body);
        entry.body_has_video = /video_url|videos\\/|hls|m3u8|\\.mp4/i.test(body);
      }
    } catch (e) { entry.body_error = String(e).slice(0, 300); }
    if (network.length < 120) network.push(entry);
  });

  const test = { input, network, started_at: new Date().toISOString() };
  try {
    const response = await page.goto(input, { waitUntil: "domcontentloaded", timeout: 30000 });
    test.http_status = response?.status() ?? null;
    await page.waitForTimeout(10000);
    for (let i = 0; i < 4; i++) {
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await page.waitForTimeout(1200);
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
        const videos = [...root.querySelectorAll("video, video source")].map(v => ({
          src: v.currentSrc || v.src || v.getAttribute("src") || "",
          poster: v.poster || "",
          type: v.getAttribute("type") || "",
          width: v.videoWidth || v.width || 0,
          height: v.videoHeight || v.height || 0
        })).filter(v => v.src || v.poster);
        return { text: (root.innerText || "").slice(0, 1800), image_count: imgs.length, images: imgs.slice(0, 50), video_count: videos.length, videos: videos.slice(0, 30) };
      };
      const entries = performance.getEntriesByType("resource")
        .map(x => x.name).filter(x => /(graphql|photo|story|permalink|ajax|api|pinterest|pinimg|\\.m3u8|\\.mp4|\\.m4s)/i.test(x)).slice(0, 150);
      const meta = [...document.querySelectorAll('meta[property^="og:"], meta[name^="twitter:"]')].map(x => ({
        name: x.getAttribute("property") || x.getAttribute("name"),
        content: x.content || ""
      })).filter(x => /image|video|title|url/i.test(x.name || ""));
      return {
        article_count: articles.length,
        articles: articles.slice(0, 12).map(summarize),
        page: summarize(document),
        meta,
        resource_hints: entries,
        html_length: document.documentElement?.outerHTML?.length || 0,
        body_text: (document.body?.innerText || "").slice(0, 6000)
      };
    });
  } catch (e) {
    test.error = String(e);
    try { test.final_url = page.url(); test.title = await page.title(); } catch {}
  }
  test.finished_at = new Date().toISOString();
  output.tests.push(test);
  fs.mkdirSync("browser-probe-output", { recursive: true });
  fs.writeFileSync("browser-probe-output/browser-probe.partial.json", JSON.stringify(output, null, 2));
  await context.close();
}
await browser.close();
output.finished_at = new Date().toISOString();
fs.mkdirSync("browser-probe-output", { recursive: true });
fs.writeFileSync("browser-probe-output/browser-probe.json", JSON.stringify(output, null, 2));
console.log(JSON.stringify(output.tests.map(t => ({
  input: t.input, final_url: t.final_url, title: t.title,
  articles: t.dom?.article_count, images: t.dom?.page?.image_count,
  videos: t.dom?.page?.video_count, network: t.network?.length, error: t.error
})), null, 2));
