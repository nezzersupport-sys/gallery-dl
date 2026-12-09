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
    """Select the single primary Facebook post/ad image, not page chrome assets."""
    import re
    from html.parser import HTMLParser
    from html import unescape
    from urllib.parse import urlparse, parse_qs

    class _ImageParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.primary = []
            self.images = []

        def add(self, value, primary=False):
            value = unescape((value or "").replace("\\\\/", "/").strip())
            if value.startswith("//"):
                value = "https:" + value
            if not value:
                return
            target = self.primary if primary else self.images
            if value not in target:
                target.append(value)

        def handle_starttag(self, tag, attrs):
            values = {key.lower(): value for key, value in attrs if key}
            if tag.lower() == "meta":
                key = (values.get("property") or values.get("name") or "").lower()
                if key in ("og:image", "og:image:url", "twitter:image"):
                    self.add(values.get("content"), primary=True)
            elif tag.lower() == "img":
                self.add(values.get("src"))
                self.add(values.get("data-src"))
                self.add(values.get("data-original"))
                for candidate in (values.get("srcset") or "").split(","):
                    self.add(candidate.strip().split(" ")[0])

    parser = _ImageParser()
    parser.feed(page or "")
    raw = (page or "").replace("\\\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
    for match in re.findall(r'https?://[^"\\s<>]+', raw):
        if "fbcdn.net" in match or "fbsbx.com" in match:
            parser.add(match.rstrip("),;"))

    def valid(value):
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        if (parsed.scheme not in ("http", "https")
                or not (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))):
            return False
        # Reject common page chrome, branding, tracking and profile assets.
        if any(token in path for token in (
                "logo", "icon", "favicon", "sprite", "profile", "avatar",
                "s50x50", "s32x32", "s24x24", "pixel")):
            return False
        return True

    # Open Graph is the image Facebook itself advertises for the post/ad.
    # Prefer it over incidental logos and UI images found in the page source.
    for value in parser.primary:
        if valid(value):
            return [value]

    candidates = []
    for value in parser.images:
        if valid(value) and value not in candidates:
            candidates.append(value)
    if not candidates:
        return []

    def image_score(value):
        parsed = urlparse(value)
        query = parse_qs(parsed.query)
        dimensions = []
        for key in ("width", "height", "w", "h"):
            for item in query.get(key, []):
                match = re.search(r"\\d+", item)
                if match:
                    dimensions.append(int(match.group(0)))
        score = max(dimensions) if dimensions else 0
        lowered = value.lower()
        if any(token in lowered for token in ("p360x360", "s320x320", "s200x200")):
            score = min(score, 360)
        if "stp=dst-jpg_s" in lowered or "stp=dst-webp_s" in lowered:
            match = re.search(r"_s(\\d+)x(\\d+)", lowered)
            if match:
                score = max(score, int(match.group(1)), int(match.group(2)))
        return score

    candidates.sort(key=image_score, reverse=True)
    return candidates[:1]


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
                    diagnostics["extraction_method"] = "facebook_page_html_image_fallback"
                    diagnostics["facebook_fallback_reason"] = "gallery-dl KeyError: fbid"
                    diagnostics["facebook_fallback_images"] = len(fallback_images)
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = "No Facebook CDN image found in canonical post HTML"
            return _result(error=message, code=code, diagnostics=diagnostics)

        return _result(urls=found, code=code, diagnostics=diagnostics)
    except BaseException as exc:
        diagnostics["exception_type"] = type(exc).__name__

        # gallery-dl currently assumes Facebook post images expose an fbid
        # query parameter. Some public page/ad posts do not, so use the
        # page's Open Graph image as a single-image fallback in that case.
        if isinstance(exc, KeyError) and exc.args == ("fbid",) and facebook_page_html:
            try:
                from html.parser import HTMLParser
                from html import unescape
                from urllib.parse import urlparse

                class _FacebookImageParser(HTMLParser):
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

                parser = _FacebookImageParser()
                parser.feed(facebook_page_html)
                for image_url in parser.images:
                    parsed_image = urlparse(image_url)
                    image_host = (parsed_image.hostname or "").lower()
                    if (parsed_image.scheme in ("http", "https")
                            and (image_host.endswith("fbcdn.net")
                                 or image_host.endswith("fbsbx.com"))):
                        diagnostics["extraction_method"] = "facebook_og_image_fallback"
                        diagnostics["facebook_fallback_reason"] = "gallery-dl KeyError: fbid"
                        diagnostics["facebook_fallback_images"] = len(parser.images)
                        return _result(urls=[image_url], diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = "No Facebook CDN image found in Open Graph metadata"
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
