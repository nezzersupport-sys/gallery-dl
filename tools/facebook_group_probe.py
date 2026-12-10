#!/usr/bin/env python3
"""Probe public Facebook group-post URLs and emit structured diagnostics.

Uses anonymous HTTP requests only: no login, cookies, browser profile, or
private session. It does not bypass Facebook access controls.
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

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


def decode_native_post(url: str):
    """Return (owner_id, post_id) from a native_post base64 token, if present."""
    parsed = urllib.parse.urlparse(url)
    values = urllib.parse.parse_qs(parsed.query)
    for value in values.get("_wt_next", []) + values.get("next", []):
        match = re.search(r"native_post/([A-Za-z0-9_=-]+)", value)
        if not match:
            continue
        token = match.group(1)
        try:
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode(
                "utf-8", "ignore"
            )
        except Exception:
            continue
        # Example decoded form: S:_I61582916214806:VK:3053585804989791
        numbers = re.findall(r"\d+", raw)
        if len(numbers) >= 2:
            return numbers[-2], numbers[-1]
    return None, None


def candidate_urls(input_url: str) -> list[str]:
    candidates = [input_url]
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

    expanded, seen = [], set()
    for url in candidates:
        parsed = urllib.parse.urlparse(url)
        for host in dict.fromkeys((parsed.netloc, "www.facebook.com", "m.facebook.com")):
            variant = urllib.parse.urlunparse(
                (parsed.scheme or "https", host, parsed.path, parsed.params,
                 parsed.query, parsed.fragment)
            )
            if variant not in seen:
                seen.add(variant)
                expanded.append(variant)
    return expanded


def fetch(url: str, timeout: int) -> dict:
    redirects = RecordingRedirectHandler()
    opener = urllib.request.build_opener(redirects)
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.8,ar;q=0.5",
    })
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(12 * 1024 * 1024)
            charset = response.headers.get_content_charset() or "utf-8"
            page = raw.decode(charset, "replace")
            status, final_url = response.status, response.geturl()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        raw = exc.read(12 * 1024 * 1024)
        page = raw.decode("utf-8", "replace")
        status, final_url = exc.code, exc.geturl()
        content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
    except Exception as exc:
        return {"requested_url": url, "error": f"{type(exc).__name__}: {exc}",
                "redirect_chain": redirects.chain}

    normalized = html.unescape(page).replace(r"\/", "/")
    title_match = re.search(r"<title[^>]*>(.*?)</title>", normalized, re.I | re.S)
    title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else ""
    marker_counts = {
        marker: len(re.findall(marker, normalized, re.I)) for marker in PHOTO_MARKERS
    }
    image_urls = []
    for found in IMAGE_RE.findall(normalized):
        clean = found.replace("&amp;", "&").rstrip("),;")
        if clean not in image_urls:
            image_urls.append(clean)
    login_wall = bool(re.search(
        r"log in or sign up|login_form|login\.php|unified/login_via",
        title + " " + final_url + " " + normalized[:30000], re.I
    ))
    return {
        "requested_url": url, "status": status, "final_url": final_url,
        "content_type": content_type, "html_length": len(page), "title": title,
        "login_wall_detected": login_wall, "photo_marker_counts": marker_counts,
        "photo_marker_total": sum(marker_counts.values()),
        "fbcdn_image_url_count": len(image_urls),
        "fbcdn_image_samples": image_urls[:20],
        "redirect_chain": redirects.chain, "_html": page,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect anonymous Facebook group-post responses and print JSON diagnostics."
    )
    parser.add_argument("url", help="Facebook share, group permalink, or post URL")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--max-pages", type=int, default=8)
    parser.add_argument("--save-html", help="Directory for fetched HTML response files")
    args = parser.parse_args()
    if urllib.parse.urlparse(args.url).scheme not in ("http", "https"):
        parser.error("URL must start with http:// or https://")

    queue, queued = candidate_urls(args.url), set()
    results, saved = [], []
    while queue and len(results) < max(1, args.max_pages):
        url = queue.pop(0)
        if url in queued:
            continue
        queued.add(url)
        result = fetch(url, args.timeout)
        page = result.pop("_html", None)
        if page is not None and args.save_html:
            os.makedirs(args.save_html, exist_ok=True)
            path = os.path.join(args.save_html, f"response_{len(results) + 1}.html")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(page)
            result["saved_html"] = path
            saved.append(path)
        results.append(result)
        # A share link often reveals its real group permalink only after redirect.
        final_url = result.get("final_url")
        if final_url and final_url != url:
            for candidate in candidate_urls(final_url):
                if candidate not in queued and candidate not in queue:
                    queue.append(candidate)

    successful = [r for r in results if "error" not in r]
    best = max(successful, key=lambda r: (
        r.get("photo_marker_total", 0), r.get("fbcdn_image_url_count", 0)
    ), default=None)
    summary_fields = (
        "requested_url", "status", "final_url", "title", "login_wall_detected",
        "html_length", "photo_marker_counts", "photo_marker_total",
        "fbcdn_image_url_count", "fbcdn_image_samples",
    )
    report = {
        "input_url": args.url,
        "mode": "anonymous_public_http_only",
        "cookie_or_session_use": False,
        "attempt_count": len(results),
        "best_response_index": results.index(best) if best else None,
        "best_response_summary": ({k: best.get(k) for k in summary_fields} if best else None),
        "attempts": results,
        "saved_html_files": saved,
        "interpretation": (
            "Photo markers or CDN images were observed; inspect samples and saved HTML."
            if best and (best.get("photo_marker_total", 0) or best.get("fbcdn_image_url_count", 0))
            else "No public photo markers or CDN image URLs were observed."
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if best else 2


if __name__ == "__main__":
    sys.exit(main())
