#!/usr/bin/env python3
"""Extract publicly rendered Facebook post photos with anonymous Chromium.

This is an experimental fallback/probe only. It uses no login, cookies,
persistent profile, private API, or access-control bypass.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright


def inspect_page(page, label: str, output: Path) -> dict:
    data = page.evaluate("""() => {
      const images = Array.from(document.images).map(img => {
        const src = img.currentSrc || img.src || "";
        const visible = !!(img.getClientRects().length &&
          getComputedStyle(img).visibility !== "hidden" &&
          getComputedStyle(img).display !== "none");
        const width = img.naturalWidth || img.width || 0;
        const height = img.naturalHeight || img.height || 0;
        let host = "";
        try { host = new URL(src).hostname; } catch (_) {}
        return {src, alt: img.alt || "", width, height, visible, host};
      }).filter(x => x.src);
      return {
        title: document.title,
        url: location.href,
        text: document.body ? (document.body.innerText || "").slice(0, 30000) : "",
        image_count: images.length,
        visible_image_count: images.filter(x => x.visible).length,
        images: images.slice(0, 200)
      };
    }""")
    screenshot = output / f"facebook-{label}.png"
    try:
        page.screenshot(path=str(screenshot), full_page=True, animations="disabled")
        data["screenshot"] = str(screenshot)
    except Exception as exc:
        data["screenshot_error"] = f"{type(exc).__name__}: {exc}"
    return data


def photo_candidates(view: dict) -> list[dict]:
    """Keep visible, sufficiently large Facebook CDN images; deduplicate URLs."""
    found = []
    seen = set()
    for image in view.get("images", []):
        src = image.get("src", "")
        host = urlparse(src).hostname or ""
        if (not image.get("visible") or image.get("width", 0) < 180
                or image.get("height", 0) < 120
                or not (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))
                or src in seen):
            continue
        seen.add(src)
        found.append({
            "url": src,
            "width": image["width"],
            "height": image["height"],
            "alt": image.get("alt", ""),
        })
    return found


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
        "extracted_images": [],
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
            view = inspect_page(page, "initial", output)
            report["views"].append(view)
            report["extracted_images"].extend(photo_candidates(view))

            # Dismiss only a normal, visible public dialog; never touch login fields.
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(900)
                report["interactions"].append({"action": "press_escape"})
            except Exception as exc:
                report["interactions"].append({"action": "press_escape", "error": str(exc)})

            for selector in (
                'div[role="dialog"] [aria-label="Close"]',
                '[aria-label="Close"]',
                'div[role="dialog"] [data-testid="close"]',
            ):
                try:
                    locator = page.locator(selector).first
                    if locator.count() and locator.is_visible():
                        locator.click(timeout=1200)
                        page.wait_for_timeout(700)
                        report["interactions"].append({
                            "action": "dismiss_visible_dialog", "selector": selector
                        })
                        break
                except Exception:
                    continue

            view = inspect_page(page, "after-dismiss", output)
            report["views"].append(view)
            report["extracted_images"].extend(photo_candidates(view))

            # Open the largest visible photo to reveal any public multi-photo viewer.
            try:
                index = page.locator("img").evaluate_all("""els => {
                  const eligible = els.map((e, i) => ({e, i})).filter(({e}) =>
                    e.getClientRects().length &&
                    getComputedStyle(e).visibility !== "hidden" &&
                    e.naturalWidth >= 180 && e.naturalHeight >= 120 &&
                    /fbcdn\\.net|fbsbx\\.com/.test(e.currentSrc || e.src));
                  eligible.sort((a, b) =>
                    (b.e.naturalWidth*b.e.naturalHeight) -
                    (a.e.naturalWidth*a.e.naturalHeight));
                  return eligible.length ? eligible[0].i : -1;
                }""")
                if index >= 0:
                    page.locator("img").nth(index).click(timeout=2500)
                    page.wait_for_timeout(1600)
                    report["interactions"].append({"action": "open_largest_visible_photo"})
                    view = inspect_page(page, "photo-viewer", output)
                    report["views"].append(view)
                    report["extracted_images"].extend(photo_candidates(view))
            except Exception as exc:
                report["interactions"].append({
                    "action": "open_largest_visible_photo",
                    "error": f"{type(exc).__name__}: {exc}",
                })

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(900)
            view = inspect_page(page, "mobile", output)
            report["views"].append(view)
            report["extracted_images"].extend(photo_candidates(view))

        except Exception as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"
            try:
                report["views"].append(inspect_page(page, "error-state", output))
            except Exception:
                pass
        finally:
            context.close()
            browser.close()

    # Preserve first-seen order while removing duplicates across page states.
    unique = {}
    for item in report["extracted_images"]:
        unique.setdefault(item["url"], item)
    report["extracted_images"] = list(unique.values())
    report["extracted_image_count"] = len(unique)

    path = output / "browser-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
