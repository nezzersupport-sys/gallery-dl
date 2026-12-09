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

def _facebook_largest_image_urls(urls):
    """Keep the largest Facebook image using pixel dimensions, then file size."""
    import re
    from urllib.parse import urlparse, parse_qs

    ranked = []
    for value in urls or []:
        parsed = urlparse(value)
        query = parse_qs(parsed.query)
        width = height = 0
        for key in ("width", "w", "height", "h"):
            values = query.get(key, [])
            if values:
                match = re.search(r"\\d+", values[0])
                if match:
                    number = int(match.group(0))
                    if key in ("width", "w"):
                        width = max(width, number)
                    else:
                        height = max(height, number)
        # Facebook often encodes resized variants in stp/path tokens.
        match = re.search(r"(?:^|[_-])(?:s|p)(\\d{2,5})x(\\d{2,5})", value, re.I)
        if match:
            width = max(width, int(match.group(1)))
            height = max(height, int(match.group(2)))
        area = width * height
        ranked.append([area, 0, value])

    # When URLs do not expose dimensions, compare actual CDN file sizes.
    unknown = [item for item in ranked if item[0] == 0]
    if unknown:
        from concurrent.futures import ThreadPoolExecutor
        def file_size(item):
            try:
                response = requests.head(
                    item[2], allow_redirects=True, timeout=(2, 3)
                )
                try:
                    item[1] = int(response.headers.get("Content-Length") or 0)
                finally:
                    response.close()
            except Exception:
                pass
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(file_size, unknown[:30]))

    if not ranked:
        return []
    best = max(ranked, key=lambda item: (item[0], item[1]))
    # If Facebook exposes neither dimensions nor file size, do not guess.
    if best[0] == 0 and best[1] == 0:
        return [item[2] for item in ranked]
    return [best[2]]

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
                    if candidate_response.status_code < 400:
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
                    diagnostics["extraction_method"] = "facebook_first_photo_media_attachment"
                    diagnostics["facebook_fallback_reason"] = "gallery-dl KeyError: fbid"
                    diagnostics["facebook_fallback_images"] = len(fallback_images)
                    diagnostics["facebook_attachment_id"] = _facebook_page_image_urls.last_attachment_id
                    diagnostics["facebook_attachment_source"] = "__isMedia:Photo"
                    diagnostics["facebook_images_before_filter"] = len(fallback_images)
                    fallback_images = _facebook_largest_image_urls(fallback_images)
                    diagnostics["facebook_images_after_filter"] = len(fallback_images)
                    diagnostics["facebook_image_filter"] = "largest_pixel_area_then_file_size"
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = _facebook_page_image_urls.last_reason or "No Facebook CDN image found in canonical post HTML"
                diagnostics["facebook_photo_marker_count"] = facebook_page_html.count('"__isMedia":"Photo"')
                diagnostics["facebook_page_has_fbcdn"] = ("fbcdn.net" in facebook_page_html or "fbsbx.com" in facebook_page_html)
                diagnostics.update(_facebook_page_structure_probe(facebook_page_html))
            return _result(error=message, code=code, diagnostics=diagnostics)

        if "facebook.com" in url.lower() and len(found) > 1:
            diagnostics["facebook_images_before_filter"] = len(found)
            found = _facebook_largest_image_urls(found)
            diagnostics["facebook_images_after_filter"] = len(found)
            diagnostics["facebook_image_filter"] = "largest_pixel_area_then_file_size"
        return _result(urls=found, code=code, diagnostics=diagnostics)
    except BaseException as exc:
        diagnostics["exception_type"] = type(exc).__name__

        # Use structured post media data; do not substitute OG/page icons.
        if isinstance(exc, KeyError) and exc.args == ("fbid",) and facebook_page_html:
            try:
                fallback_images = _facebook_page_image_urls(facebook_page_html)
                if fallback_images:
                    diagnostics["extraction_method"] = "facebook_first_photo_media_attachment"
                    diagnostics["facebook_fallback_reason"] = "gallery-dl KeyError: fbid"
                    diagnostics["facebook_fallback_images"] = len(fallback_images)
                    diagnostics["facebook_attachment_id"] = _facebook_page_image_urls.last_attachment_id
                    diagnostics["facebook_attachment_source"] = "__isMedia:Photo"
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = _facebook_page_image_urls.last_reason or "No valid URL in first Photo media attachment"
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
