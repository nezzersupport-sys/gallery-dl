#!/usr/bin/env python3
"""Render a public Facebook URL in a clean Chromium browser and save evidence.

No login, cookies, persistent profile, or access-control bypass is used.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright


def inspect_page(page, label: str, output: Path) -> dict:
    data = page.evaluate("""() => {
      const body = document.body;
      const images = Array.from(document.images).map(img => ({
        src: img.currentSrc || img.src || "",
        alt: img.alt || "",
        width: img.naturalWidth || img.width || 0,
        height: img.naturalHeight || img.height || 0
      })).filter(x => x.src);
      return {
        title: document.title,
        url: location.href,
        text: body ? (body.innerText || "").slice(0, 30000) : "",
        image_count: images.length,
        images: images.slice(0, 100)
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
            page.wait_for_timeout(4000)
            report["views"].append(inspect_page(page, "desktop", output))

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(1500)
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


if __name__ == "__main__":
    raise SystemExit(main())
