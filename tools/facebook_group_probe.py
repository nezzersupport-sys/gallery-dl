#!/usr/bin/env python3
"""Probe public Facebook group-post URLs and emit structured diagnostics.

No login, cookies, browser profile, or private session is used. This tool is
for diagnosing what an anonymous HTTP request can see; it does not bypass
Facebook access controls.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from typing import Optional

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
IMAGE_RE = re.compile(
    r'https?://[^\s\\\"\'<>]+(?:fbcdn\.net|fbsbx\.com)[^\s\\\"\'<>]*',
    re.I,
)
PHOTO_MARKERS = (
    r'"__isMedia"\s*:\s*"Photo"',
    r'"__typename"\s*:\s*"Photo"',
    r'"media_type"\s*:\s*"photo"',
    r'"photo_image"',
)


class RecordingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        super().__init__()
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append({"status": code, "url": newurl})
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def decode_native_post(url: str) -> tuple[Optional[str], Optional[str]]:
    """Return (owner_id, post_id) from Facebook's base64 native_post token."""
    parsed = urllib.parse.urlparse(url)
    values = urllib.parse.parse_qs(parsed.query)
    candidates = values.get("_wt_next", []) + values.get("next", [])
    for value in candidates:
        match = re.search(r"native_post/([A-Za-z0-9_=-]+)", value)
        if not match:
            continue
        token = urllib.parse.unquote(match.group(1))
        try:
            import base64
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode(
                "utf-8", "ignore"
            )
        except Exception:
            continue
        # Typical token: UzpfSTYx...OlZLOjMw...
        decoded = raw
        if raw.startswith("S:"):
            decoded = raw[2:]
        parts = decoded.split(":")
        if len(parts) >= 3:
            owner = re.sub(r"\D", "", parts[-2])
            post = re.sub(r"\D", "", parts[-1])
            if owner and post:
                return owner, post
    return None, None


def candidate_urls(input_url: str) -> list[str]:
    parsed = urllib.parse.urlparse(input_url)
    host = parsed.netloc.lower()
    candidates = [input_url]
    # Keep the original share URL first; add canonical alternatives only when
    # a group permalink can be identified from the redirect or input URL.
    group_match = re.search(
        r"/groups/(\d+)/(?:permalink|posts)/(\d+)", input_url, re.I
    )
    if group_match:
        group_id, post_id = group_match.groups()
        candidates.extend([
            f"https://www.facebook.com/groups/{group_id}/permalink/{post_id}/",
            f"https://www.facebook.com/groups/{group_id}/posts/{post_id}/",
        ])
    owner, post = decode_native_post(input_url)
    if owner and post:
        candidates.append(
            "https://www.facebook.com/story.php?"
            + urllib.parse.urlencode({"story_fbid": post, "id": owner})
        )
    # Try mobile host variants for every unique URL, without adding cookies.
    expanded = []
    seen = set()
    for url in candidates:
        p = urllib.parse.urlparse(url)
        for h in (p.netloc, "m.facebook.com", "www.facebook.com"):
            variant = urllib.parse.urlunparse(
                (p.scheme or "https", h, p.path, p.params, p.query, p.fragment)
            )
            if variant not in seen:
                seen.add(variant)
                expanded.append(variant)
    return expanded


def fetch(url: str, timeout: int) -> dict:
    redirect_handler = RecordingRedirectHandler()
    opener = urllib.request.build_opener(redirect_handler)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.8,ar;q=0.5",
        },
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(12 * 1024 * 1024)
            charset = response.headers.get_content_charset() or "utf-8"
            page = raw.decode(charset, "replace")
            status = response.status
            final_url = response.geturl()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        raw = exc.read(12 * 1024 * 1024)
        page = raw.decode("utf-8", "replace")
        status, final_url = exc.code, exc.geturl()
        content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
    except Exception as exc:
        return {
            "requested_url": url,
            "error": f"{type(exc).__name__}: {exc}",
            "redirect_chain": redirect_handler.chain,
        }

    normalized = html.unescape(page).replace(r"\/", "/")
    title_match = re.search(r"<title[^>]*>(.*?)</title>", normalized, re.I | re.S)
    title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else ""
    photo_counts = {
        marker: len(re.findall(marker, normalized, re.I)) for marker in PHOTO_MARKERS
    }
    image_urls = []
    for match in IMAGE_RE.findall(normalized):
        clean = match.replace("&amp;", "&").rstrip("),;")
        if clean not in image_urls:
            image_urls.append(clean)
    login_wall = bool(re.search(
        r"log in or sign up|login_form|login\.php|unified/login_via",
        title + " " + final_url + " " + normalized[:30000],
        re.I,
    ))
    return {
        "requested_url": url,
        "status": status,
        "final_url": final_url,
        "content_type": content_type,
        "html_length": len(page),
        "title": title,
        "login_wall_detected": login_wall,
        "photo_marker_counts": photo_counts,
        "photo_marker_total": sum(photo_counts.values()),
        "fbcdn_image_url_count": len(image_urls),
        "fbcdn_image_samples": image_urls[:20],
        "redirect_chain": redirect_handler.chain,
        "_html": page,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect public Facebook group-post URL responses and print JSON diagnostics."
    )
    parser.add_argument("url", help="Facebook share, group permalink, or post URL")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--max-pages", type=int, default=8)
    parser.add_argument("--save-html", help="Directory in which to save fetched HTML pages")
    args = parser.parse_args()

    if urllib.parse.urlparse(args.url).scheme not in ("http", "https"):
        parser.error("URL must start with http:// or https://")

    results = []
    saved = []
    for index, url in enumerate(candidate_urls(args.url)[: max(1, args.max_pages)]):
        result = fetch(url, args.timeout)
        page = result.pop("_html", None)
        if page is not None and args.save_html:
            import os
            os.makedirs(args.save_html, exist_ok=True)
            path = os.path.join(args.save_html, f"response_{index + 1}.html")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(page)
            result["saved_html"] = path
            saved.append(path)
        results.append(result)

    best = max(
        (r for r in results if "error" not in r),
        key=lambda r: (r.get("photo_marker_total", 0), r.get("fbcdn_image_url_count", 0)),
        default=None,
    )
    report = {
        "input_url": args.url,
        "mode": "anonymous_public_http_only",
        "cookie_or_session_use": False,
        "attempt_count": len(results),
        "best_response_index": results.index(best) if best else None,
        "best_response_summary": (
            {k: best.get(k) for k in (
                "requested_url", "status", "final_url", "title",
                "login_wall_detected", "html_length", "photo_marker_counts",
                "photo_marker_total", "fbcdn_image_url_count", "fbcdn_image_samples"
            )} if best else None
        ),
        "attempts": results,
        "saved_html_files": saved,
        "interpretation": (
            "Photo markers or CDN images were observed; inspect samples and saved HTML."
            if best and (best.get("photo_marker_total", 0) or best.get("fbcdn_image_url_count", 0))
            else "No usable public photo markers were observed in the fetched responses."
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if best else 2


if __name__ == "__main__":
    sys.exit(main())
