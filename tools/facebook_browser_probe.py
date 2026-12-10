#!/usr/bin/env python3
"""Inspect a public Facebook post in a clean anonymous Chromium session.

No login, cookies, persistent profile, or access-control bypass is used.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from playwright.sync_api import sync_playwright


def inspect_page(page, label: str, output: Path) -> dict:
    data = page.evaluate("""() => {
      const images = Array.from(document.images).map(img => ({
        src: img.currentSrc || img.src || "",
        alt: img.alt || "",
        width: img.naturalWidth || img.width || 0,
        height: img.naturalHeight || img.height || 0,
        visible: !!(img.getClientRects().length && getComputedStyle(img).visibility !== "hidden")
      })).filter(x => x.src);
      const backgrounds = Array.from(document.querySelectorAll('[style*="background-image"]'))
        .map(el => ({style: el.getAttribute('style') || '', text: (el.innerText || '').slice(0,160)}))
        .filter(x => x.style.includes('url(')).slice(0, 40);
      return {
        title: document.title,
        url: location.href,
        text: document.body ? (document.body.innerText || "").slice(0, 30000) : "",
        image_count: images.length,
        visible_image_count: images.filter(x => x.visible).length,
        images: images.slice(0, 150),
        backgrounds
      };
    }""")
    screenshot = output / f"facebook-{label}.png"
    try:
        page.screenshot(path=str(screenshot), full_page=True, animations="disabled")
        data["screenshot"] = str(screenshot)
    except Exception as exc:
        data["screenshot_error"] = f"{type(exc).__name__}: {exc}"
    return data


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--output", default="browser-check")
    parser.add_argument("--timeout", type=int, default=45000)
    args = parser.parse_args()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "input_url": args.url,
        "mode": "clean_anonymous_chromium",
        "cookies_or_login_used": False,
        "views": [],
        "interactions": [],
        "error": None,
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            locale="en-US",
            timezone_id="UTC",
            viewport={"width": 1440, "height": 1000},
            device_scale_factor=1,
        )
        page = context.new_page()
        page.set_default_navigation_timeout(args.timeout)
        try:
            response = page.goto(args.url, wait_until="domcontentloaded")
            report["http_status"] = response.status if response else None
            try:
                page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass
            page.wait_for_timeout(3500)
            report["views"].append(inspect_page(page, "before-dismiss", output))

            # Dismiss Facebook's public login prompt if it is a normal dismissible dialog.
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(1200)
                report["interactions"].append({"action": "press_escape", "result": "attempted"})
            except Exception as exc:
                report["interactions"].append({"action": "press_escape", "error": str(exc)})

            # Try visible close controls only; never interact with login fields.
            for selector in [
                'div[role="dialog"] [aria-label="Close"]',
                '[aria-label="Close"]',
                'div[role="dialog"] [data-testid="close"]'
            ]:
                try:
                    locator = page.locator(selector).first
                    if awaitable_count(locator):
                        locator.click(timeout=1200)
                        page.wait_for_timeout(800)
                        report["interactions"].append({"action": "dismiss_close_control", "selector": selector})
                        break
                except Exception:
                    pass

            report["views"].append(inspect_page(page, "after-dismiss", output))

            # Open the largest visible post image to test whether Facebook exposes a multi-photo viewer.
            try:
                target = page.locator("img").evaluate_all("""els => {
                  const visible = els.filter(e => e.getClientRects().length &&
                    getComputedStyle(e).visibility !== 'hidden' &&
                    e.naturalWidth > 180 && e.naturalHeight > 120);
                  visible.sort((a,b) => (b.naturalWidth*b.naturalHeight)-(a.naturalWidth*a.naturalHeight));
                  return visible.length ? visible[0] : null;
                }""")
                if target:
                    # Re-find by source to avoid clicking a detached node.
                    src = target.get_attribute("src") if hasattr(target, "get_attribute") else None
                    candidate = page.locator("img").filter(has=page.locator("body")).first
                    if src:
                        candidate = page.locator("img").evaluate_all("""els => {
                          const e = els.find(x => x.getAttribute('src') === %s);
                          return e ? true : false;
                        }""" % json.dumps(src))
                    # Click the largest visible image by its current bounding box.
                    await page.locator("img").evaluate("""els => {
                      const visible = els.filter(e => e.getClientRects().length &&
                        getComputedStyle(e).visibility !== 'hidden' &&
                        e.naturalWidth > 180 && e.naturalHeight > 120);
                      visible.sort((a,b) => (b.naturalWidth*b.naturalHeight)-(a.naturalWidth*a.naturalHeight));
                      if (visible.length) visible[0].click();
                    }""")
                    page.wait_for_timeout(1800)
                    report["interactions"].append({"action": "click_largest_visible_image", "result": "attempted"})
                    report["views"].append(inspect_page(page, "after-image-click", output))
            except Exception as exc:
                report["interactions"].append({"action": "click_largest_visible_image", "error": f"{type(exc).__name__}: {exc}"})

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(1000)
            report["views"].append(inspect_page(page, "mobile", output))
        except Exception as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"
            try:
                report["views"].append(inspect_page(page, "error-state", output))
            except Exception:
                pass
        finally:
            context.close()
            browser.close()

    path = output / "browser-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def awaitable_count(locator) -> bool:
    return locator.count() > 0


if __name__ == "__main__":
    raise SystemExit(main())
