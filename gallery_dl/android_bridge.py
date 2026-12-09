# Android bridge for the Nezzer Link Images prototype.
# Captures gallery-dl output and returns actionable diagnostics to Android.
import contextlib
import io
import json
import sys
import requests


class _Capture(io.StringIO):
    """StringIO compatible with gallery-dl's CLI stream setup."""

    def reconfigure(self, **kwargs):
        return None


def _result(urls=None, error="", code=0, diagnostics=None):
    return json.dumps({
        "urls": urls or [],
        "error": error or "",
        "code": int(code or 0),
        "diagnostics": diagnostics or {},
    })



def _facebook_page_image_urls(page):
    """Extract image URLs from Facebook HTML metadata, img tags and embedded JSON."""
    import re
    from html.parser import HTMLParser
    from html import unescape
    from urllib.parse import urlparse

    class _ImageParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.images = []

        def add(self, value):
            value = unescape((value or "").replace("\\\\/", "/").strip())
            if value.startswith("//"):
                value = "https:" + value
            if value and value not in self.images:
                self.images.append(value)

        def handle_starttag(self, tag, attrs):
            values = {key.lower(): value for key, value in attrs if key}
            if tag.lower() == "meta":
                key = (values.get("property") or values.get("name") or "").lower()
                if key in ("og:image", "og:image:url", "twitter:image"):
                    self.add(values.get("content"))
            elif tag.lower() == "img":
                self.add(values.get("src"))
                self.add(values.get("data-src"))
                self.add(values.get("data-original"))
                for candidate in (values.get("srcset") or "").split(","):
                    self.add(candidate.strip().split(" ")[0])

    parser = _ImageParser()
    parser.feed(page or "")
    # Facebook frequently embeds CDN image URLs in escaped Relay/Comet JSON
    # rather than in HTML image tags.
    raw = (page or "").replace("\\\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
    for match in re.findall(r'https?://[^"\\\s<>]+', raw):
        if "fbcdn.net" in match or "fbsbx.com" in match:
            parser.add(match.rstrip("),;"))
    result = []
    for value in parser.images:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme in ("http", "https")
                and (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))
                and value not in result):
            result.append(value)
    return result[:30]

def _facebook_images_over_100kb(urls):
    """Keep images over 100 KiB; preserve candidates if Facebook hides file sizes."""
    from concurrent.futures import ThreadPoolExecutor
    import re
    from urllib.parse import urlparse

    minimum_size = 100 * 1024
    candidates = []
    seen = set()
    for value in urls or []:
        if value in seen:
            continue
        seen.add(value)
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme in ("http", "https")
                and (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))):
            candidates.append(value)

    def inspect(value):
        size = 0
        # HEAD is cheapest. Do not require Content-Type: some Facebook CDN
        # responses omit it even when Content-Length is present.
        try:
            response = requests.head(
                value, allow_redirects=True, timeout=(3, 5)
            )
            try:
                size = int(response.headers.get("Content-Length") or 0)
            finally:
                response.close()
        except Exception:
            pass

        # Some Facebook CDN endpoints reject HEAD or omit its length.
        # A one-byte range can expose the total in Content-Range.
        if size <= 0:
            try:
                response = requests.get(
                    value, headers={"Range": "bytes=0-0"},
                    allow_redirects=True, stream=True, timeout=(3, 6)
                )
                try:
                    content_range = response.headers.get("Content-Range") or ""
                    match = re.search(r"/(\\d+)$", content_range)
                    if match:
                        size = int(match.group(1))
                    elif response.status_code == 200:
                        # If Range is ignored, Content-Length may describe
                        # the complete response. Close without consuming it.
                        size = int(response.headers.get("Content-Length") or 0)
                finally:
                    response.close()
            except Exception:
                pass
        return (size, value)

    if not candidates:
        return [], {"measured": 0, "qualified": 0, "unknown": 0, "fallback": False}

    with ThreadPoolExecutor(max_workers=6) as pool:
        inspected = list(pool.map(inspect, candidates[:60]))

    qualified = [
        value for size, value in sorted(
            inspected, key=lambda item: item[0], reverse=True
        ) if size > minimum_size
    ]
    measured = sum(1 for size, _ in inspected if size > 0)
    unknown = len(inspected) - measured

    # Never return an empty result solely because Facebook blocked size
    # inspection. In that case retain the original extracted image URLs;
    # diagnostics make clear that the 100 KiB rule could not be verified.
    if not qualified and measured == 0:
        return candidates, {
            "measured": 0, "qualified": 0, "unknown": unknown,
            "fallback": True,
        }

    return qualified, {
        "measured": measured, "qualified": len(qualified),
        "unknown": unknown, "fallback": False,
    }

def _facebook_page_structure_probe(page):
    """Return bounded samples around actual Facebook CDN image URLs and media keys."""
    import re

    source = page or ""
    url_pattern = re.compile(r'https?://[^"\'\s<>]*?fbcdn\.net[^"\'\s<>]*', re.I)
    url_matches = list(url_pattern.finditer(source))
    counts = {
        "facebook_is_media_token_count": source.count("__isMedia"),
        "facebook_photo_word_count": len(re.findall(r"Photo", source, re.I)),
        "facebook_escaped_is_media_count": source.count('\\\\"__isMedia\\\\"'),
        "facebook_html_entity_is_media_count": source.count("&quot;__isMedia&quot;"),
        "facebook_fbcdn_url_count": len(url_matches),
        "facebook_media_keyword_counts": {
            key: len(re.findall(pattern, source, re.I))
            for key, pattern in {
                "photo": r"photo",
                "attachment": r"attachment",
                "image": r"image",
                "story": r"story",
                "comet": r"comet",
                "media": r"media",
                "creation_story": r"creation_story",
            }.items()
        },
    }

    # Sample URLs from across the page, not just the first fbcdn occurrence.
    url_samples = []
    if url_matches:
        sample_count = min(7, len(url_matches))
        indexes = sorted(set(
            round(i * (len(url_matches) - 1) / (sample_count - 1))
            for i in range(sample_count)
        )) if sample_count > 1 else [0]
        for index in indexes:
            match = url_matches[index]
            url_samples.append({
                "url": match.group(0)[:260],
                "context": re.sub(r"\s+", " ", source[max(0, match.start() - 180):match.end() + 220])[:650],
            })
    counts["facebook_fbcdn_samples"] = url_samples

    keyword_samples = []
    for token in ('"photo"', '"attachments"', '"image"', '"creation_story"', 'comet_photo'):
        position = source.lower().find(token.lower())
        if position >= 0:
            keyword_samples.append({
                "token": token,
                "context": re.sub(r"\s+", " ", source[max(0, position - 220):position + 500])[:700],
            })
    counts["facebook_media_keyword_samples"] = keyword_samples
    return counts


def _facebook_og_image_urls(page):
    """Return public Facebook CDN images advertised by Open Graph metadata."""
    from html.parser import HTMLParser
    from html import unescape
    from urllib.parse import urlparse

    class _ImageParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.images = []

        def handle_starttag(self, tag, attrs):
            if tag.lower() != "meta":
                return
            values = {key.lower(): value for key, value in attrs if key}
            key = (values.get("property") or values.get("name") or "").lower()
            if key in ("og:image", "og:image:url", "twitter:image"):
                value = unescape((values.get("content") or "").strip())
                if value and value not in self.images:
                    self.images.append(value)

    parser = _ImageParser()
    parser.feed(page or "")
    result = []
    for image_url in parser.images:
        parsed = urlparse(image_url)
        image_host = (parsed.hostname or "").lower()
        if (parsed.scheme in ("http", "https")
                and (image_host.endswith("fbcdn.net")
                     or image_host.endswith("fbsbx.com"))
                and image_url not in result):
            result.append(image_url)
    return result


def _clean_input_url(value):
    # Keep the first URL only; ignore copied error text around it.
    import re
    raw = (value or "").strip()
    raw = re.sub(r"\s*\.\s*", ".", raw)
    match = re.search(r"https?://[^\s<>\"']+", raw, re.I)
    if not match:
        return ""
    candidate = match.group(0).strip().rstrip(".,;:!?)】》")
    # Facebook share links have a stable token; discard any appended text.
    fb = re.match(
        r"(https?://(?:www\.)?facebook\.com/share/(?:r|p)/[A-Za-z0-9_-]+/?).*",
        candidate, re.I
    )
    if fb:
        candidate = fb.group(1)
    return candidate

def extract(url):
    url = _clean_input_url(url)
    if not url:
        return _result(error="لم أتمكن من العثور على رابط صالح. ألصق الرابط وحده أو مع النص المحيط به.")

    diagnostics = {
        "input_url": url,
        "resolved_url": url,
        "http_status": None,
        "content_type": "",
        "page_title": "",
        "gallery_dl_exit_code": None,
        "stdout_lines": 0,
    }

    # Resolve known short/share links before handing them to gallery-dl.
    # share.google is a Google redirect domain and is not itself an extractor.
    host = url.lower().split("/", 3)[2] if "://" in url else ""
    should_resolve = (
        "facebook.com/share/" in url.lower()
        or host == "share.google"
        or host.endswith(".share.google")
    )
    facebook_page_html = ""
    if should_resolve:
        try:
            from urllib.parse import urlsplit, urlunsplit
            original = urlsplit(url)
            hosts = [original.netloc]
            if original.netloc.lower() in ("facebook.com", "www.facebook.com"):
                hosts += ["m.facebook.com", "mbasic.facebook.com", "touch.facebook.com"]
            attempts = []
            response = None
            browser_headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Linux; Android 15; SM-G9910) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,ar;q=0.7",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
            }
            for host in hosts:
                candidate_url = urlunsplit((original.scheme, host, original.path, original.query, original.fragment))
                try:
                    candidate_response = requests.get(
                        candidate_url, allow_redirects=True, timeout=12,
                        headers=browser_headers,
                    )
                    attempts.append({
                        "host": host,
                        "status": candidate_response.status_code,
                        "final_url": candidate_response.url,
                        "content_type": candidate_response.headers.get("Content-Type", ""),
                    })
                    if response is not None:
                        response.close()
                    response = candidate_response
                    # A 200 response is not enough: Facebook often serves the
                    # share wrapper itself with HTTP 200. Continue through the
                    # mobile hosts until one resolves to the actual post URL.
                    from urllib.parse import urlparse as _urlparse
                    final_path = _urlparse(candidate_response.url).path.lower()
                    if (candidate_response.status_code < 400
                            and "/share/" not in final_path):
                        break
                except requests.RequestException as attempt_error:
                    attempts.append({"host": host, "error": str(attempt_error)[:180]})
            if response is None:
                raise requests.RequestException("All Facebook host attempts failed")
            diagnostics["facebook_http_attempts"] = attempts
            diagnostics["resolved_url"] = response.url
            diagnostics["http_status"] = response.status_code
            diagnostics["content_type"] = response.headers.get("Content-Type", "")
            diagnostics["redirect_chain"] = [item.url for item in response.history]

            # Facebook may redirect a public share URL through the post URL
            # and then force an unauthenticated visitor to login_via/login.
            # Recover the post URL from the redirect history before using the
            # final login URL as input to gallery-dl.
            if "facebook.com" in url.lower():
                from urllib.parse import urlsplit, urlunsplit
                for history_response in response.history:
                    history_parts = urlsplit(history_response.url)
                    history_path = history_parts.path.lower()
                    if ("/posts/" in history_path
                            or "/permalink/" in history_path
                            or "/photo.php" in history_path
                            or "/photos/" in history_path):
                        clean_host = "www.facebook.com"
                        diagnostics["resolved_url"] = urlunsplit((
                            "https", clean_host, history_parts.path,
                            history_parts.query, ""
                        ))
                        diagnostics["facebook_resolution"] = "redirect_chain_post_url"
                        break

            if "text" in diagnostics["content_type"].lower() or "html" in diagnostics["content_type"].lower():
                import re
                from html import unescape
                from urllib.parse import urljoin, urlparse
                page = response.text[:500000]
                if "facebook.com" in url.lower():
                    facebook_page_html = page
                match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
                if match:
                    diagnostics["page_title"] = re.sub(r"\s+", " ", match.group(1)).strip()[:180]

                # Facebook /share/p/ and /share/r/ may return an HTML page
                # without a redirect. Parse HTML attributes independent of order.
                if "facebook.com/share/" in url.lower() and "/share/" in urlparse(response.url).path.lower():
                    from html.parser import HTMLParser

                    class _FacebookMetaParser(HTMLParser):
                        def __init__(self):
                            super().__init__()
                            self.candidates = []

                        def handle_starttag(self, tag, attrs):
                            values = {key.lower(): value for key, value in attrs if key}
                            if tag.lower() == "link" and "canonical" in (values.get("rel") or "").lower().split():
                                self.candidates.append(values.get("href", ""))
                            if tag.lower() == "meta" and (values.get("property") or "").lower() == "og:url":
                                self.candidates.append(values.get("content", ""))

                    parser = _FacebookMetaParser()
                    parser.feed(page)
                    for raw_candidate in parser.candidates:
                        candidate = urljoin(response.url, unescape(raw_candidate or "").strip())
                        parts = urlparse(candidate)
                        if (parts.scheme in ("http", "https")
                                and (parts.hostname or "").lower().endswith("facebook.com")
                                and "/share/" not in parts.path.lower()):
                            diagnostics["resolved_url"] = candidate
                            diagnostics["facebook_resolution"] = "html_canonical_or_og_url"
                            break
            url = diagnostics["resolved_url"]
            response.close()

            # The share wrapper may expose only the canonical post URL.
            # Fetch that post page too: its image data is often embedded in
            # Comet/Relay JSON and is not present in the wrapper's OG tags.
            if "facebook.com" in url.lower() and diagnostics.get("facebook_resolution"):
                try:
                    post_response = requests.get(
                        url, allow_redirects=True, timeout=12,
                        headers=browser_headers,
                    )
                    diagnostics["facebook_post_fetch_status"] = post_response.status_code
                    diagnostics["facebook_post_fetch_url"] = post_response.url
                    if (post_response.status_code < 400
                            and "html" in post_response.headers.get("Content-Type", "").lower()):
                        facebook_page_html = post_response.text[:1500000]
                        diagnostics["facebook_post_html_length"] = len(facebook_page_html)
                    post_response.close()
                except requests.RequestException as post_error:
                    diagnostics["facebook_post_fetch_error"] = str(post_error)[:180]
        except requests.RequestException as exc:
            return _result(
                error="تعذر فتح رابط المشاركة وتحويله إلى الصفحة الأصلية: {}".format(exc),
                diagnostics=diagnostics,
            )

    # Google Images result pages (imgres) carry the original image URL
    # in the "imgurl" query parameter. gallery-dl does not extract imgres pages.
    try:
        from urllib.parse import urlparse, parse_qs, unquote
        parsed = urlparse(url)
        if parsed.hostname and parsed.hostname.lower() in ("www.google.com", "google.com") and parsed.path == "/imgres":
            params = parse_qs(parsed.query)
            image_values = params.get("imgurl") or params.get("imgurlt") or []
            if image_values:
                image_url = unquote(image_values[0]).strip()
                image_parsed = urlparse(image_url)
                if image_parsed.scheme in ("http", "https") and image_parsed.netloc:
                    diagnostics["resolved_url"] = url
                    diagnostics["image_source_url"] = image_url
                    diagnostics["extraction_method"] = "google_imgres_imgurl"
                    return _result(urls=[image_url], diagnostics=diagnostics)
    except Exception as exc:
        diagnostics["google_imgres_error"] = "{}: {}".format(type(exc).__name__, exc)

    stdout = _Capture()
    stderr = _Capture()
    old_argv = sys.argv[:]
    try:
        sys.argv = ["gallery-dl", "--get-urls", "--no-colors", url]
        import gallery_dl
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = gallery_dl.main()

        output_lines = stdout.getvalue().splitlines()
        diagnostics["gallery_dl_exit_code"] = code
        diagnostics["stdout_lines"] = len(output_lines)
        found = []
        for line in output_lines:
            value = line.strip()
            if value.startswith(("https://", "http://")) and value not in found:
                found.append(value)

        if not found:
            message = stderr.getvalue().strip() or (
                "لم يُرجع gallery-dl روابط صور. قد تكون الصفحة محمية أو تتطلب تسجيل الدخول."
            )
            if (("KeyError - 'fbid'" in message or "KeyError: 'fbid'" in message)
                    and facebook_page_html):
                fallback_images = _facebook_page_image_urls(facebook_page_html)
                if fallback_images:
                    diagnostics["extraction_method"] = "facebook_post_images_over_100kb"
                    diagnostics["facebook_fallback_reason"] = "gallery-dl KeyError: fbid"
                    diagnostics["facebook_fallback_images"] = len(fallback_images)
                    diagnostics["facebook_images_before_filter"] = len(fallback_images)
                    fallback_images, filter_stats = _facebook_images_over_100kb(fallback_images)
                    diagnostics["facebook_images_after_filter"] = len(fallback_images)
                    diagnostics["facebook_image_filter"] = "all_images_over_100kb"
                    diagnostics["facebook_image_size_checks"] = filter_stats
                    if filter_stats["fallback"]:
                        diagnostics["facebook_image_filter_fallback"] = "size_unavailable_preserved_candidates"
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = "No Facebook CDN image found in canonical post HTML"
            return _result(error=message, code=code, diagnostics=diagnostics)

        if "facebook.com" in url.lower() and len(found) > 1:
            diagnostics["facebook_images_before_filter"] = len(found)
            found, filter_stats = _facebook_images_over_100kb(found)
            diagnostics["facebook_images_after_filter"] = len(found)
            diagnostics["facebook_image_filter"] = "all_images_over_100kb"
            diagnostics["facebook_image_size_checks"] = filter_stats
            if filter_stats["fallback"]:
                diagnostics["facebook_image_filter_fallback"] = "size_unavailable_preserved_candidates"
        return _result(urls=found, code=code, diagnostics=diagnostics)
    except BaseException as exc:
        diagnostics["exception_type"] = type(exc).__name__

        # Use structured post media data; do not substitute OG/page icons.
        if isinstance(exc, KeyError) and exc.args == ("fbid",) and facebook_page_html:
            try:
                fallback_images = _facebook_page_image_urls(facebook_page_html)
                if fallback_images:
                    diagnostics["extraction_method"] = "facebook_post_images_over_100kb"
                    diagnostics["facebook_fallback_reason"] = "gallery-dl KeyError: fbid"
                    diagnostics["facebook_fallback_images"] = len(fallback_images)
                    diagnostics["facebook_images_before_filter"] = len(fallback_images)
                    fallback_images, filter_stats = _facebook_images_over_100kb(fallback_images)
                    diagnostics["facebook_images_after_filter"] = len(fallback_images)
                    diagnostics["facebook_image_filter"] = "all_images_over_100kb"
                    diagnostics["facebook_image_size_checks"] = filter_stats
                    if filter_stats["fallback"]:
                        diagnostics["facebook_image_filter_fallback"] = "size_unavailable_preserved_candidates"
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = "No Facebook CDN image found in canonical post HTML"
                diagnostics["facebook_photo_marker_count"] = facebook_page_html.count('"__isMedia":"Photo"')
                diagnostics["facebook_page_has_fbcdn"] = ("fbcdn.net" in facebook_page_html or "fbsbx.com" in facebook_page_html)
                diagnostics.update(_facebook_page_structure_probe(facebook_page_html))
            except Exception as fallback_exc:
                diagnostics["facebook_fallback_error"] = "{}: {}".format(
                    type(fallback_exc).__name__, fallback_exc
                )

        return _result(
            error="{}: {}".format(type(exc).__name__, exc),
            diagnostics=diagnostics,
        )
    finally:
        sys.argv = old_argv
