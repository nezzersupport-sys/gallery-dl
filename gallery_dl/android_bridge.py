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
    """Extract the first Photo attachment URL from Facebook embedded post data."""
    import re
    from html import unescape
    from urllib.parse import urlparse

    source = (page or "").replace("\\/", "/").replace("\\u0026", "&")
    marker = '"__isMedia":"Photo"'
    position = source.find(marker)
    if position < 0:
        _facebook_page_image_urls.last_reason = "photo_media_marker_not_found"
        return []

    end = source.find('"target_group"', position)
    if end < 0:
        next_media = source.find('"__isMedia"', position + len(marker))
        end = next_media if next_media >= 0 else min(len(source), position + 50000)
    media = source[position:end]

    # Match the same first-photo media segment used by gallery-dl.
    url_match = re.search(r'"url"\s*:\s*"((?:\\.|[^"\\])*)"', media)
    if not url_match:
        _facebook_page_image_urls.last_reason = "photo_media_url_not_found"
        return []

    raw_url = url_match.group(1)
    try:
        image_url = unescape(json.loads('"' + raw_url + '"' )).strip()
    except Exception:
        image_url = unescape(raw_url.replace("\\/", "/").replace("\\u0026", "&")).strip()

    parsed = urlparse(image_url)
    host = (parsed.hostname or "").lower()
    if (parsed.scheme not in ("http", "https")
            or not (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))):
        _facebook_page_image_urls.last_reason = "photo_media_url_not_facebook_cdn"
        return []

    id_match = re.search(r'"id"\s*:\s*"([^"]+)"', media)
    _facebook_page_image_urls.last_attachment_id = id_match.group(1) if id_match else ""
    _facebook_page_image_urls.last_reason = ""
    return [image_url]


_facebook_page_image_urls.last_attachment_id = ""
_facebook_page_image_urls.last_reason = ""


def _facebook_page_structure_probe(page):
    """Return compact clues about Facebook's embedded media representation."""
    import re

    source = page or ""
    counts = {
        "facebook_is_media_token_count": source.count("__isMedia"),
        "facebook_photo_word_count": len(re.findall(r"Photo", source, re.I)),
        "facebook_escaped_is_media_count": source.count(r"\\"__isMedia\\""),
        "facebook_html_entity_is_media_count": source.count("&quot;__isMedia&quot;"),
        "facebook_fbcdn_url_count": len(re.findall(r"https?[^\\s\\\"']*fbcdn\\.net", source, re.I)),
    }
    positions = []
    for token in ("__isMedia", "&quot;__isMedia&quot;", "fbcdn.net"):
        position = source.find(token)
        if position >= 0 and all(abs(position - old) > 250 for old in positions):
            positions.append(position)
    snippets = []
    for position in positions[:3]:
        snippet = re.sub(r"\\s+", " ", source[max(0, position - 260):position + 520])
        snippets.append(snippet[:800])
    counts["facebook_structure_samples"] = snippets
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
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = _facebook_page_image_urls.last_reason or "No Facebook CDN image found in canonical post HTML"
                diagnostics["facebook_photo_marker_count"] = facebook_page_html.count('"__isMedia":"Photo"')
                diagnostics["facebook_page_has_fbcdn"] = ("fbcdn.net" in facebook_page_html or "fbsbx.com" in facebook_page_html)
                diagnostics.update(_facebook_page_structure_probe(facebook_page_html))
            return _result(error=message, code=code, diagnostics=diagnostics)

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
