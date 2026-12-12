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


def _result(urls=None, videos=None, video_headers=None, video_file="", error="", code=0, diagnostics=None):
    return json.dumps({
        "urls": urls or [],
        "videos": videos or [],
        "video_headers": video_headers or {},
        "video_file": video_file or "",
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
            value = unescape(re.sub(r"\\+/", "/", (value or "")).strip())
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
    # Comet/Relay payloads may encode CDN URLs as JSON unicode escapes or
    # percent-encoded strings. Decode those representations before scanning;
    # otherwise only the visible <img> rendition may be found while media URLs
    # hidden in the embedded shared-post payload are missed.
    raw = unescape(page or "")
    # Decode JSON unicode escapes used by Facebook Relay/Comet media payloads.
    raw = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda match: chr(int(match.group(1), 16)),
        raw,
    )
    raw = (raw.replace("\\\\/", "/").replace("\\/", "/")
               .replace("\\\\u0026", "&").replace("\\u0026", "&")
               .replace("\\\\u003d", "=").replace("\\u003d", "=")
               .replace("&amp;", "&"))
    from urllib.parse import unquote
    scan_sources = (raw, unquote(raw), unquote(unquote(raw)))
    for source in scan_sources:
        for match in re.findall(r'https?://[^"\s<>\\]+', source):
            if "fbcdn.net" in match or "fbsbx.com" in match:
                parser.add(match.rstrip("),;]"))
    result = []
    for value in parser.images:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme in ("http", "https")
                and (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))
                and value not in result):
            result.append(value)
    # Preserve later album photos that occur deeper in the embedded payload.
    return result[:300]

def _facebook_large_image_urls(urls, min_side=600):
    """Keep normal Facebook post-image renditions and ignore UI assets/icons.

    Facebook content photos use CDN rendition paths such as /v/t45.1600-4/
    and /v/t39.30808-5/. UI assets commonly use rsrc.php, while profile
    thumbnails commonly use the -1 rendition. Prefer the content-image
    signature; when explicit dimensions exist, reject small renditions.
    No HEAD/GET requests or image downloads are performed.
    """
    import re
    from urllib.parse import urlparse, parse_qs

    candidates = []
    seen = set()
    for value in urls or []:
        if value in seen:
            continue
        seen.add(value)
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        path = parsed.path.lower()
        if (parsed.scheme not in ("http", "https")
                or not (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))):
            continue

        # Ignore Facebook interface resources, logos and profile-photo renditions.
        if path.endswith("/rsrc.php") or "/rsrc.php/" in path:
            continue
        rendition = re.search(r"/v/t\d+\.\d+-(\d+)/", path)
        if not rendition:
            continue
        rendition_number = int(rendition.group(1))
        if rendition_number == 1:
            continue
        if not re.search(r"\.(?:jpe?g|png|webp)(?:$|/)", path, re.I):
            continue

        widths = []
        heights = []
        query = parse_qs(parsed.query)
        for key in ("width", "w", "maxwidth"):
            for raw in query.get(key, []):
                match = re.search(r"\d+", raw)
                if match:
                    widths.append(int(match.group(0)))
        for key in ("height", "h", "maxheight"):
            for raw in query.get(key, []):
                match = re.search(r"\d+", raw)
                if match:
                    heights.append(int(match.group(0)))

        # Explicit Facebook rendition dimensions, when present.
        for match in re.finditer(r"(?:^|[_-])(?:s|p)(\d{2,5})x(\d{2,5})(?=$|[_?&.])", value, re.I):
            widths.append(int(match.group(1)))
            heights.append(int(match.group(2)))
        for match in re.finditer(r"(?:^|[_-])c\d+(?:\.\d+){1,3}\.(\d{2,5})\.(\d{2,5})", value, re.I):
            widths.append(int(match.group(1)))
            heights.append(int(match.group(2)))

        # If Facebook states dimensions, require a genuinely large rendition.
        # If it omits them, the normal post-photo CDN rendition signature is
        # sufficient; unlike rsrc.php/profile assets, it identifies content media.
        width = max(widths or [0])
        height = max(heights or [0])
        if (width and height) and (width < min_side or height < min_side):
            continue
        score = width * height if width and height else rendition_number
        candidates.append((score, value))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return [value for _, value in candidates], {
        "method": "facebook_content_image_rendition",
        "minimum_side_px_when_exposed": min_side,
        "matched": len(candidates),
        "network_size_checks": 0,
        "excluded_ui_assets": True,
        "dimension_fallback": "normal_post_photo_cdn_rendition",
    }

def _facebook_page_structure_probe(page):
    """Return bounded samples around actual Facebook CDN image URLs and media keys."""
    import re

    source = page or ""
    url_pattern = re.compile(r'https?://[^"\'\s<>]*?fbcdn\.net[^"\'\s<>]*', re.I)
    url_matches = list(url_pattern.finditer(source))
    counts = {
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

    # Expose bounded identifiers/contexts for the original embedded page story.
    for key, token in {
        "facebook_attached_story_key_count": "attached_story",
        "facebook_original_story_owner_id_count": "100079760209181",
        "facebook_original_story_id_count": "1205418608793468",
    }.items():
        counts[key] = source.count(token)
    counts["facebook_original_photo_id_samples"] = list(dict.fromkeys(
        re.findall(r"120541[0-9]{10}", source)
    ))[:12]
    owner_pos = source.find("100079760209181")
    counts["facebook_original_owner_context"] = (
        re.sub(r"\s+", " ", source[max(0, owner_pos - 900):owner_pos + 1800])[:2200]
        if owner_pos >= 0 else ""
    )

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





def _facebook_original_story_image_urls(page):
    """Find CDN renditions for the embedded page story in Facebook group-share HTML."""
    import re
    from html import unescape
    from urllib.parse import urlparse

    source = unescape(page or "")
    # Facebook Bloks embeds URLs with escaped slashes (https:\/\/).
    # Normalize both one- and two-level JSON escaping before URL matching.
    source = source.replace("\\\\/", "/").replace("\\/", "/")
    owner_id = "100079760209181"
    story_id = "1205418608793468"
    if owner_id not in source or story_id not in source:
        return [], {"facebook_original_story_image_count": 0,
                    "facebook_original_story_image_ids": []}

    # The live Bloks payload exposes the original Photo IDs separately from
    # the CDN rendition IDs. Its image nodes are serialized as URL strings,
    # so select only renditions whose filename carries this story's unique
    # 120541 media namespace; never use the group's 493288... preview.
    pattern = re.compile(
        r'https?://[^"\'\s<>]*?(?:scontent\.)[^"\'\s<>]*?/'
        r'v/t[^/]+/\d+_(120541\d{10})_[^"\'\s<>]*?\.(?:jpg|jpeg|png|webp)'
        r'[^"\'\s<>]*',
        re.I,
    )
    images = []
    media_ids = []
    for match in pattern.finditer(source):
        uri = match.group(0).replace("\\/", "/").replace("&amp;", "&")
        parsed = urlparse(uri)
        if not (parsed.hostname or "").lower().endswith("fbcdn.net"):
            continue
        media_id = match.group(1)
        if uri not in images:
            images.append(uri)
            media_ids.append(media_id)

    # Preserve page order and cap only duplicates, not dimensions or file size.
    return images, {
        "facebook_original_story_image_count": len(images),
        "facebook_original_story_image_ids": media_ids[:12],
        "facebook_original_story_image_source": "embedded_story_120541_cdn_renditions",
    }


def _facebook_attached_story_image_urls(page):
    """Extract original album photos from every nested attached_story Relay object."""
    import json
    import re
    from html import unescape
    from urllib.parse import urlparse

    source = unescape(page or "")
    # Keep JSON unicode escapes intact; json.loads decodes them safely. Only
    # normalize Facebook's escaped URL slashes before scanning JSON objects.
    source = source.replace("\\\\/", "/").replace("\\/", "/")
    marker = re.compile(r'"attached_story"\s*:\s*\{')
    position = 0
    parsed_count = 0
    marker_count = 0
    best_images = []
    best_photo_ids = []

    def object_end(text, start):
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return index + 1
        return -1

    def collect_photos(value, images, photo_ids):
        if isinstance(value, dict):
            viewer = value.get("viewer_image") or {}
            image = value.get("image") or {}
            uri = viewer.get("uri") or image.get("uri")
            parsed = urlparse(uri or "")
            host = (parsed.hostname or "").lower()
            photo_id = str(value.get("id") or "")
            if (parsed.scheme in ("http", "https")
                    and (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))
                    and uri not in images):
                images.append(uri)
                photo_ids.append(photo_id)
            for child in value.values():
                collect_photos(child, images, photo_ids)
        elif isinstance(value, list):
            for child in value:
                collect_photos(child, images, photo_ids)

    while True:
        match = marker.search(source, position)
        if not match:
            break
        marker_count += 1
        start = match.end() - 1
        end = object_end(source, start)
        position = match.end()
        if end < 0:
            continue
        try:
            attached = json.loads(source[start:end])
            parsed_count += 1
        except Exception:
            continue

        images = []
        photo_ids = []
        collect_photos(attached, images, photo_ids)
        # Some pages repeat the same Relay story at multiple nesting levels.
        # Keep the richest photo set instead of returning the first partial node.
        if len(images) > len(best_images):
            best_images = images
            best_photo_ids = photo_ids

    if best_images:
        return best_images, {
            "facebook_attached_story_found": True,
            "facebook_attached_story_photo_count": len(best_images),
            "facebook_attached_story_image_source": "attached_story.viewer_image.uri",
            "facebook_attached_story_marker_count": marker_count,
            "facebook_attached_story_parsed_object_count": parsed_count,
            "facebook_attached_story_photo_id_samples": best_photo_ids[:12],
        }

    return [], {
        "facebook_attached_story_found": False,
        "facebook_attached_story_photo_count": 0,
        "facebook_attached_story_image_source": "",
        "facebook_attached_story_marker_count": marker_count,
        "facebook_attached_story_parsed_object_count": parsed_count,
        "facebook_attached_story_photo_id_samples": [],
    }



def _facebook_album_photo_node_image_urls(page):
    """Extract image renditions adjacent to Facebook Relay Photo nodes.

    Group-share pages can expose the original post's album as Photo nodes
    outside the attached_story object. Match each CDN URL to its nearby
    __isMedia=Photo node and owner context, then keep the richest album owner.
    """
    import re
    from html import unescape
    from urllib.parse import urlparse

    source = unescape(page or "")
    source = source.replace("\\\\/", "/").replace("\\/", "/")
    photo_positions = [m.start() for m in re.finditer(
        r'"__isMedia"\s*:\s*"Photo"', source, re.I
    )]
    if not photo_positions:
        return [], {"facebook_album_photo_node_count": 0,
                    "facebook_album_photo_node_image_count": 0}

    url_pattern = re.compile(
        r"""https?://scontent-[^"'\s<>]+?\.(?:jpg|jpeg|png|webp)(?:\?[^"'\s<>]*)?""",
        re.I,
    )
    albums = {}
    for match in url_pattern.finditer(source):
        uri = match.group(0).replace("\\/", "/").replace("&amp;", "&")
        parsed = urlparse(uri)
        if not (parsed.hostname or "").lower().endswith("fbcdn.net"):
            continue

        nearby_start = max(0, match.start() - 1800)
        nearby_end = min(len(source), match.end() + 1800)
        nearby = source[nearby_start:nearby_end]
        nearest_distance = min(abs(pos - match.start()) for pos in photo_positions)
        if nearest_distance > 1800:
            continue
        owner_match = re.search(
            r'"owner"\s*:\s*\{[^}]{0,300}?"id"\s*:\s*"([0-9]{8,20})"',
            nearby,
        )
        if not owner_match:
            continue
        owner_id = owner_match.group(1)

        filename = parsed.path.rsplit("/", 1)[-1]
        dimensions = re.search(r"(?:mx|s)([0-9]{2,4})x([0-9]{2,4})", uri)
        area = (int(dimensions.group(1)) * int(dimensions.group(2))
                if dimensions else 0)
        album = albums.setdefault(owner_id, {})
        previous = album.get(filename)
        if previous is None or area > previous[0]:
            album[filename] = (area, uri)

    if not albums:
        return [], {"facebook_album_photo_node_count": len(photo_positions),
                    "facebook_album_photo_node_image_count": 0}

    owner_id, selected = max(albums.items(), key=lambda item: len(item[1]))
    images = [item[1] for item in selected.values()]
    return images, {
        "facebook_album_photo_node_count": len(photo_positions),
        "facebook_album_photo_node_image_count": len(images),
        "facebook_album_photo_node_owner_id": owner_id,
        "facebook_album_photo_node_source": "relay_photo_node_cdn_uri",
    }


def _facebook_embedded_post_image_urls(page):
    """Extract CDN photos scoped to nested Facebook article cards."""
    import re
    from html import unescape
    from html.parser import HTMLParser
    from urllib.parse import urlparse

    class _ArticleParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.articles = []
            self.active = []
            self.tag_stack = []

        def handle_starttag(self, tag, attrs):
            values = {key.lower(): value for key, value in attrs if key}
            if values.get("role", "").lower() == "article":
                item = {"depth": len(self.tag_stack), "text": [], "images": []}
                self.articles.append(item)
                self.active.append((len(self.tag_stack), item))
            if tag.lower() in ("img", "source"):
                for key in ("src", "data-src", "data-original"):
                    value = values.get(key, "")
                    if not value:
                        continue
                    value = unescape(value).replace("\\\\/", "/")
                    if value.startswith("//"):
                        value = "https:" + value
                    parsed = urlparse(value)
                    host = (parsed.hostname or "").lower()
                    if (parsed.scheme in ("http", "https")
                            and (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))):
                        for _, article in self.active:
                            if value not in article["images"]:
                                article["images"].append(value)
            if tag.lower() not in ("img", "source", "br", "hr", "meta", "link", "input"):
                self.tag_stack.append(tag.lower())

        def handle_endtag(self, tag):
            tag = tag.lower()
            for index in range(len(self.tag_stack) - 1, -1, -1):
                if self.tag_stack[index] == tag:
                    del self.tag_stack[index:]
                    break
            depth = len(self.tag_stack)
            self.active = [(start_depth, item) for start_depth, item in self.active
                           if start_depth < depth]

        def handle_data(self, data):
            for _, article in self.active:
                article["text"].append(data)

    parser = _ArticleParser()
    try:
        parser.feed(page or "")
    except Exception:
        return [], {"facebook_article_blocks": 0, "facebook_article_image_candidates": 0}

    candidates = [
        (item["depth"], item["images"], " ".join(item["text"])[:180])
        for item in parser.articles if item["images"]
    ]
    if not candidates:
        return [], {
            "facebook_article_blocks": len(parser.articles),
            "facebook_article_image_candidates": 0,
            "facebook_article_samples": [],
        }

    # Select the deepest article containing product media; retain all its images.
    deepest = max(depth for depth, _, _ in candidates)
    selected = []
    for depth, images, _ in candidates:
        if depth == deepest:
            for image_url in images:
                if image_url not in selected:
                    selected.append(image_url)
    return selected, {
        "facebook_article_blocks": len(parser.articles),
        "facebook_article_image_candidates": len(selected),
        "facebook_article_samples": [
            {"depth": depth, "image_count": len(images), "text": text}
            for depth, images, text in candidates[:8]
        ],
    }


def _facebook_page_title(page):
    """Read the document title without treating page metadata as media."""
    import re
    from html import unescape
    match = re.search(r"<title[^>]*>(.*?)</title>", page or "", re.I | re.S)
    return unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip() if match else ""


def _facebook_video_thumbnail_urls(page):
    """Extract only explicit video preview/poster images from Facebook HTML."""
    from html.parser import HTMLParser
    from html import unescape
    from urllib.parse import urlparse
    import re

    class _VideoPreviewParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.images = []

        def add(self, value):
            value = unescape((value or "").replace("\\\\/", "/").strip())
            if value.startswith("//"):
                value = "https:" + value
            parsed = urlparse(value)
            host = (parsed.hostname or "").lower()
            if (parsed.scheme in ("http", "https")
                    and (host.endswith("fbcdn.net") or host.endswith("fbsbx.com"))
                    and value not in self.images):
                self.images.append(value)

        def handle_starttag(self, tag, attrs):
            values = {key.lower(): value for key, value in attrs if key}
            if tag.lower() == "meta":
                key = (values.get("property") or values.get("name") or "").lower()
                if key in ("og:image", "og:image:url", "twitter:image",
                           "og:video:thumbnail"):
                    self.add(values.get("content"))
            elif tag.lower() == "video":
                self.add(values.get("poster"))

    parser = _VideoPreviewParser()
    parser.feed(page or "")
    # Some Comet pages keep the preview URL in a video-specific JSON field.
    source = (page or "").replace("\\\\/", "/").replace("\\u0026", "&")
    patterns = (
        r'"(?:preferred_thumbnail|video_thumbnail|thumbnailImage|thumbnail_url)"\s*:\s*"([^"]+)"',
        r'"(?:image|thumbnail)"\s*:\s*\{[^{}]{0,500}?"uri"\s*:\s*"([^"]+)"',
    )
    for pattern in patterns:
        for match in re.finditer(pattern, source, re.I):
            parser.add(match.group(1))
    return parser.images[:10]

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



def _instagram_post_image_urls(page):
    """Extract Instagram post photos from public HTML metadata and embedded media JSON."""
    import re
    from html import unescape
    from html.parser import HTMLParser
    from urllib.parse import urlparse

    source = page or ""
    raw = unescape(source)
    raw = (raw.replace("\\\\/", "/").replace("\\/", "/")
               .replace("\\u0026", "&").replace("\\\\u0026", "&")
               .replace("\\u003d", "=").replace("\\\\u003d", "=")
               .replace("&amp;", "&"))
    candidates = []
    stats = {
        "instagram_html_has_login": ("login" in raw.lower() and "password" in raw.lower()),
        "instagram_html_has_shared_data": ("__shared_data__" in raw),
        "instagram_html_has_initial_data": ("__initialdata__" in raw.lower()),
        "instagram_html_display_url_keys": len(re.findall(r"display_url", raw, re.I)),
        "instagram_html_image_versions_keys": len(re.findall(r"image_versions2", raw, re.I)),
        "instagram_html_carousel_keys": len(re.findall(r"carousel_media", raw, re.I)),
        "instagram_html_cdn_url_count": len(re.findall(r"https?[^\"' ]{0,500}(?:cdninstagram\.com|fbcdn\.net)", raw, re.I)),
    }
    post_media_keys = (
        stats["instagram_html_display_url_keys"]
        + stats["instagram_html_image_versions_keys"]
        + stats["instagram_html_carousel_keys"]
    )
    # Instagram can return a generic login/app shell with hundreds of CDN assets.
    # Never mistake those logos, icons, or profile assets for the requested post.
    if stats["instagram_html_has_login"] and not post_media_keys:
        stats["instagram_html_candidate_count"] = 0
        stats["instagram_html_photo_count"] = 0
        stats["instagram_html_candidate_samples"] = []
        stats["instagram_html_rejected_login_shell"] = True
        return [], stats


    def add(value):
        value = unescape((value or "").strip()).replace("\\\\/", "/").replace("\\/", "/")
        value = value.rstrip("\\\\")
        if value.startswith("//"):
            value = "https:" + value
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme in ("http", "https")
                and (host.endswith("cdninstagram.com") or host.endswith("fbcdn.net"))
                and value not in candidates):
            candidates.append(value)

    class _MetaParser(HTMLParser):
        def handle_starttag(self, tag, attrs):
            values = {key.lower(): value for key, value in attrs if key}
            if tag.lower() == "meta":
                key = (values.get("property") or values.get("name") or "").lower()
                if key in ("og:image", "og:image:url", "twitter:image"):
                    add(values.get("content"))
            elif tag.lower() == "img":
                for key in ("src", "data-src", "data-original"):
                    add(values.get(key))
                for item in (values.get("srcset") or "").split(","):
                    add(item.strip().split(" ")[0])

    try:
        _MetaParser().feed(source)
    except Exception:
        pass

    # First use explicit post-media keys; this is the safest way to avoid avatars.
    for pattern in (
        r'"(?:display_url|image_url|thumbnail_src)"\s*:\s*"([^"]+)"',
        r'"(?:url|src)"\s*:\s*"(https?[^"]*(?:cdninstagram\.com|fbcdn\.net)[^"]*)"',
    ):
        for match in re.finditer(pattern, raw, re.I):
            add(match.group(1))

    # Do not scan arbitrary CDN URLs: login shells contain unrelated logos,
    # avatars, and interface images that are not media from the requested post.

    # Keep likely image resources, not profile pictures or interface assets.
    filtered = []
    for value in candidates:
        parsed = urlparse(value)
        path = parsed.path.lower()
        if (re.search(r"\.(?:jpe?g|png|webp|avif)(?:$|/)", path)
                or "/t51." in path or "/t39." in path):
            if value not in filtered:
                filtered.append(value)
    stats["instagram_html_candidate_count"] = len(candidates)
    stats["instagram_html_photo_count"] = len(filtered)
    stats["instagram_html_candidate_samples"] = filtered[:3]
    return filtered[:30], stats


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

def extract(url, download_dir=None):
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

    # Pinterest short links need explicit bridge diagnostics. gallery-dl has its
    # own pinit extractor, but its internal redirect is otherwise invisible here.
    from urllib.parse import urlsplit, urlparse
    pinterest_input = (urlsplit(url).hostname or "").lower() in ("pin.it", "www.pin.it")
    if pinterest_input:
        import re
        short_code = urlsplit(url).path.strip("/").split("/", 1)[0]
        diagnostics["pinterest_short_code"] = short_code
        diagnostics["pinterest_redirect_url"] = ""
        diagnostics["pinterest_pin_id"] = ""
        diagnostics["extracted_image_count"] = 0
        diagnostics["image_url_valid"] = False
        pinterest_headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/json,*/*",
        }
        try:
            redirect_api = "https://api.pinterest.com/url_shortener/{}/redirect/".format(short_code)
            redirect_response = requests.get(
                redirect_api, headers=pinterest_headers, timeout=12,
                allow_redirects=False,
            )
            diagnostics["pinterest_redirect_http_status"] = redirect_response.status_code
            location = redirect_response.headers.get("Location", "")
            if location:
                from urllib.parse import urljoin
                location = urljoin(redirect_api, location)
            redirect_response.close()
            if not location:
                short_response = requests.get(
                    url, headers=pinterest_headers, timeout=15,
                    allow_redirects=True,
                )
                location = short_response.url if short_response.url != url else ""
                diagnostics["pinterest_shortlink_http_status"] = short_response.status_code
                short_response.close()
            if location:
                diagnostics["pinterest_redirect_url"] = location.split("#", 1)[0]
                pin_match = re.search(r"/pin/(\d+)", urlsplit(location).path)
                if pin_match:
                    diagnostics["pinterest_pin_id"] = pin_match.group(1)
                    url = location
                    diagnostics["resolved_url"] = url
            else:
                diagnostics["pinterest_redirect_error"] = "Pinterest short link did not expose a redirect target"
        except Exception as pinterest_exc:
            diagnostics["pinterest_redirect_error"] = "{}: {}".format(
                type(pinterest_exc).__name__, str(pinterest_exc)[:180]
            )

    # Resolve known short/share links before handing them to gallery-dl.
    # share.google is a Google redirect domain and is not itself an extractor.
    host = url.lower().split("/", 3)[2] if "://" in url else ""
    should_resolve = (
        "facebook.com/share/" in url.lower()
        or host == "share.google"
        or host.endswith(".share.google")
        or (
            host == "facebook.com" or host.endswith(".facebook.com")
        ) and __import__("re").search(
            r"/(?:reel|videos?|watch|posts|permalink)/", __import__("urllib.parse", fromlist=["urlsplit"]).urlsplit(url).path, __import__("re").I
        )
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
                            or "/photos/" in history_path
                            or "/reel/" in history_path
                            or "/videos/" in history_path
                            or "/watch/" in history_path):
                        clean_host = "www.facebook.com"
                        diagnostics["resolved_url"] = urlunsplit((
                            "https", clean_host, history_parts.path,
                            history_parts.query, ""
                        ))
                        diagnostics["facebook_resolution"] = (
                            "redirect_chain_reel_url" if any(
                                marker in history_path
                                for marker in ("/reel/", "/videos/", "/watch/")
                            ) else "redirect_chain_post_url"
                        )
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
            if "facebook.com" in url.lower():
                direct_path = original.path.lower()
                if __import__("re").search(
                    r"/(?:reel|videos?|watch|posts|permalink)/", direct_path, __import__("re").I
                ):
                    diagnostics.setdefault("facebook_resolution", "direct_facebook_post_url")
                    # Keep the original post URL if Facebook redirected the
                    # unauthenticated page fetch to a login screen.
                    if "/login" in url.lower():
                        url = urlunsplit((
                            original.scheme, original.netloc, original.path,
                            original.query, ""
                        ))
                        diagnostics["resolved_url"] = url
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

                        # A public group permalink can return only a preview. The earlier
                        # browser probe succeeded on the group's /posts/ representation,
                        # where Facebook emitted the actual post article and its Photo nodes.
                        # Reproduce that source selection with plain HTTP only (no WebView,
                        # cookies, login, or persisted session), across Facebook's public hosts.
                        import re as _fb_re
                        from urllib.parse import urlparse as _urlparse
                        _group_post_match = _fb_re.search(
                            r"/groups/(\d+)/(?:permalink|posts)/(\d+)",
                            _urlparse(url).path,
                            _fb_re.I,
                        )
                        _photo_marker_pattern = _fb_re.compile(
                            r'"__isMedia"\s*:\s*"Photo"|'
                            r'"__typename"\s*:\s*"Photo"',
                            _fb_re.I,
                        )
                        diagnostics["facebook_group_canonical_retry_attempted"] = False
                        diagnostics["facebook_group_initial_photo_marker_count"] = len(
                            _photo_marker_pattern.findall(facebook_page_html)
                        )
                        diagnostics["facebook_group_rendered_source_attempts"] = []
                        if _group_post_match:
                            _group_id, _post_id = _group_post_match.groups()
                            _group_posts_urls = [
                                "https://{}/groups/{}/posts/{}/".format(
                                    _host, _group_id, _post_id
                                )
                                for _host in (
                                    "www.facebook.com",
                                    "m.facebook.com",
                                    "mbasic.facebook.com",
                                    "touch.facebook.com",
                                )
                            ]
                            _best_group_html = facebook_page_html
                            _best_group_score = 0
                            for _candidate_index, _candidate_url in enumerate(
                                _group_posts_urls, 1
                            ):
                                diagnostics["facebook_group_canonical_retry_attempted"] = True
                                try:
                                    _candidate_response = requests.get(
                                        _candidate_url, allow_redirects=True,
                                        timeout=18, headers=browser_headers,
                                    )
                                    _candidate_html = (
                                        _candidate_response.text[:1500000]
                                        if _candidate_response.status_code < 400
                                        and "html" in _candidate_response.headers.get(
                                            "Content-Type", ""
                                        ).lower()
                                        else ""
                                    )
                                    _candidate_markers = len(
                                        _photo_marker_pattern.findall(_candidate_html)
                                    ) if _candidate_html else 0
                                    _candidate_attached, _candidate_attached_stats = (
                                        _facebook_attached_story_image_urls(_candidate_html)
                                    ) if _candidate_html else ([], {})
                                    _candidate_album, _candidate_album_stats = (
                                        _facebook_album_photo_node_image_urls(_candidate_html)
                                    ) if _candidate_html else ([], {})
                                    _candidate_articles, _candidate_article_stats = (
                                        _facebook_embedded_post_image_urls(_candidate_html)
                                    ) if _candidate_html else ([], {})
                                    _candidate_score = max(
                                        len(_candidate_attached),
                                        len(_candidate_album),
                                        len(_candidate_articles),
                                        _candidate_markers,
                                    )
                                    diagnostics["facebook_group_rendered_source_attempts"].append({
                                        "host": _urlparse(_candidate_url).netloc,
                                        "status": _candidate_response.status_code,
                                        "final_url": _candidate_response.url[:260],
                                        "photo_markers": _candidate_markers,
                                        "attached_story_images": len(_candidate_attached),
                                        "photo_node_images": len(_candidate_album),
                                        "article_images": len(_candidate_articles),
                                        "score": _candidate_score,
                                    })
                                    if _candidate_score > _best_group_score:
                                        _best_group_score = _candidate_score
                                        _best_group_html = _candidate_html
                                        diagnostics["facebook_post_fetch_url"] = (
                                            _candidate_response.url
                                        )
                                        diagnostics["facebook_group_canonical_retry_selected"] = True
                                        diagnostics["facebook_group_canonical_retry_status"] = (
                                            _candidate_response.status_code
                                        )
                                    _candidate_response.close()
                                except Exception as _candidate_error:
                                    diagnostics["facebook_group_rendered_source_attempts"].append({
                                        "host": _urlparse(_candidate_url).netloc,
                                        "error": str(_candidate_error)[:160],
                                    })
                            if _best_group_score > 0:
                                facebook_page_html = _best_group_html
                                diagnostics["facebook_post_html_length"] = len(
                                    facebook_page_html
                                )
                                diagnostics["facebook_group_canonical_photo_marker_count"] = len(
                                    _photo_marker_pattern.findall(facebook_page_html)
                                )
                            else:
                                diagnostics["facebook_group_canonical_retry_selected"] = False

                        # Facebook share links can carry the original post owner
                        # inside the native_post deep-link token. The group permalink
                        # preview may omit the album entirely; try the public story.php
                        # representation using those IDs, without cookies or login.
                        if _group_post_match and not _photo_marker_pattern.search(
                            facebook_page_html
                        ):
                            _story_owner_id = ""
                            _story_post_id = _group_post_match.group(2)
                            try:
                                from urllib.parse import parse_qs as _fb_parse_qs
                                import base64 as _fb_base64
                                _native_next = _fb_parse_qs(
                                    _urlparse(url).query
                                ).get("_wt_next", [""])[0]
                                _native_match = _fb_re.search(
                                    r"native_post/([A-Za-z0-9_=-]+)", _native_next
                                )
                                if _native_match:
                                    _native_token = _native_match.group(1)
                                    _native_decoded = _fb_base64.urlsafe_b64decode(
                                        _native_token + "=" * (-len(_native_token) % 4)
                                    ).decode("utf-8", "ignore")
                                    _owner_match = _fb_re.search(
                                        r"S:_I(\d+):VK:(\d+)", _native_decoded
                                    )
                                    if _owner_match:
                                        _story_owner_id = _owner_match.group(1)
                                        _story_post_id = _owner_match.group(2)
                            except Exception as _native_token_error:
                                diagnostics["facebook_native_post_token_error"] = (
                                    str(_native_token_error)[:140]
                                )

                            diagnostics["facebook_native_post_owner_id"] = _story_owner_id
                            diagnostics["facebook_native_post_story_id"] = _story_post_id
                            diagnostics["facebook_story_php_attempt_count"] = 0
                            if _story_owner_id:
                                for _story_host in ("www.facebook.com", "m.facebook.com"):
                                    _story_url = (
                                        "https://{}/story.php?story_fbid={}&id={}".format(
                                            _story_host, _story_post_id, _story_owner_id
                                        )
                                    )
                                    diagnostics["facebook_story_php_attempt_count"] += 1
                                    try:
                                        _story_response = requests.get(
                                            _story_url, allow_redirects=True,
                                            timeout=18, headers=browser_headers,
                                        )
                                        _story_status = _story_response.status_code
                                        _story_html = (
                                            _story_response.text[:1500000]
                                            if _story_status < 400 and "html" in
                                            _story_response.headers.get("Content-Type", "").lower()
                                            else ""
                                        )
                                        _story_markers = len(
                                            _photo_marker_pattern.findall(_story_html)
                                        ) if _story_html else 0
                                        diagnostics[
                                            "facebook_story_php_{}_status".format(
                                                _story_host.split(".")[0]
                                            )
                                        ] = _story_status
                                        diagnostics[
                                            "facebook_story_php_{}_photo_markers".format(
                                                _story_host.split(".")[0]
                                            )
                                        ] = _story_markers
                                        if _story_markers > len(
                                            _photo_marker_pattern.findall(facebook_page_html)
                                        ):
                                            facebook_page_html = _story_html
                                            diagnostics["facebook_post_fetch_url"] = (
                                                _story_response.url
                                            )
                                            diagnostics["facebook_post_html_length"] = len(
                                                facebook_page_html
                                            )
                                            diagnostics["facebook_story_php_selected"] = True
                                            _story_response.close()
                                            break
                                        _story_response.close()
                                    except Exception as _story_error:
                                        diagnostics[
                                            "facebook_story_php_{}_error".format(
                                                _story_host.split(".")[0]
                                            )
                                        ] = str(_story_error)[:160]
                            diagnostics.setdefault("facebook_story_php_selected", False)

                            # Try the native author's public post permalink as a
                            # separate route. Facebook sometimes serves a group
                            # wrapper for story.php while the author's /posts/
                            # route exposes the original post payload.
                            diagnostics["facebook_native_author_post_attempt_count"] = 0
                            diagnostics["facebook_native_author_post_selected"] = False
                            if _story_owner_id:
                                _native_post_urls = (
                                    "https://www.facebook.com/{}/posts/{}/".format(
                                        _story_owner_id, _story_post_id
                                    ),
                                    "https://m.facebook.com/{}/posts/{}/".format(
                                        _story_owner_id, _story_post_id
                                    ),
                                    "https://www.facebook.com/permalink.php?story_fbid={}&id={}".format(
                                        _story_post_id, _story_owner_id
                                    ),
                                )
                                for _native_index, _native_post_url in enumerate(
                                    _native_post_urls, 1
                                ):
                                    diagnostics["facebook_native_author_post_attempt_count"] += 1
                                    try:
                                        _native_response = requests.get(
                                            _native_post_url, allow_redirects=True,
                                            timeout=18, headers=browser_headers,
                                        )
                                        _native_status = _native_response.status_code
                                        _native_html = (
                                            _native_response.text[:1500000]
                                            if _native_status < 400 and "html" in
                                            _native_response.headers.get("Content-Type", "").lower()
                                            else ""
                                        )
                                        _native_title = _facebook_page_title(_native_html).lower()
                                        diagnostics[
                                            "facebook_native_author_post_{}_status".format(_native_index)
                                        ] = _native_status
                                        diagnostics[
                                            "facebook_native_author_post_{}_title".format(_native_index)
                                        ] = _native_title[:100]
                                        diagnostics[
                                            "facebook_native_author_post_{}_url".format(_native_index)
                                        ] = _native_response.url[:500]

                                        _native_login_wall = (
                                            "log in or sign up" in _native_title
                                            or "login" in _native_title
                                            or "/login" in (_native_response.url or "").lower()
                                        )
                                        _native_owner_present = _story_owner_id in _native_html
                                        _native_story_present = _story_post_id in _native_html
                                        _native_photo_markers = len(
                                            _photo_marker_pattern.findall(_native_html)
                                        ) if _native_html else 0
                                        diagnostics[
                                            "facebook_native_author_post_{}_photo_markers".format(_native_index)
                                        ] = _native_photo_markers
                                        diagnostics[
                                            "facebook_native_author_post_{}_owner_match".format(_native_index)
                                        ] = _native_owner_present
                                        diagnostics[
                                            "facebook_native_author_post_{}_story_match".format(_native_index)
                                        ] = _native_story_present

                                        if (_native_html and not _native_login_wall
                                                and _native_owner_present
                                                and _native_story_present):
                                            _native_attached, _native_attached_stats = (
                                                _facebook_attached_story_image_urls(_native_html)
                                            )
                                            if _native_attached:
                                                facebook_page_html = _native_html
                                                diagnostics.update(_native_attached_stats)
                                                diagnostics["facebook_native_author_post_selected"] = True
                                                diagnostics["facebook_native_author_post_image_scope"] = (
                                                    "attached_story_photo_nodes_only"
                                                )
                                                _native_response.close()
                                                post_response.close()
                                                return _result(
                                                    urls=_native_attached,
                                                    diagnostics=diagnostics,
                                                )

                                            _native_album, _native_album_stats = (
                                                _facebook_album_photo_node_image_urls(_native_html)
                                            )
                                            diagnostics[
                                                "facebook_native_author_post_{}_album_owner".format(_native_index)
                                            ] = _native_album_stats.get(
                                                "facebook_album_photo_node_owner_id", ""
                                            )
                                            if (_native_album and
                                                    _native_album_stats.get(
                                                        "facebook_album_photo_node_owner_id"
                                                    ) == _story_owner_id):
                                                facebook_page_html = _native_html
                                                diagnostics.update(_native_album_stats)
                                                diagnostics["facebook_native_author_post_selected"] = True
                                                diagnostics["facebook_native_author_post_image_scope"] = (
                                                    "native_author_relay_photo_nodes_only"
                                                )
                                                _native_response.close()
                                                post_response.close()
                                                return _result(
                                                    urls=_native_album,
                                                    diagnostics=diagnostics,
                                                )
                                        _native_response.close()
                                    except Exception as _native_post_error:
                                        diagnostics[
                                            "facebook_native_author_post_{}_error".format(_native_index)
                                        ] = str(_native_post_error)[:160]

                        video_path = _urlparse(url).path.lower()
                        video_html_lower = facebook_page_html.lower()
                        video_markers = (
                            '"og:video"', '"og:video:url"', '"og:video:secure_url"',
                            '<video', 'browser_native_hd_url', 'playable_url',
                            'videodeliverylegacyfields', '"videoid"', '"video_id"',
                        )
                        is_facebook_video = (
                            "/reel/" in video_path
                            or "/videos/" in video_path
                            or video_path == "/watch"
                            or video_path.rstrip("/").endswith("/watch")
                            or any(marker in video_html_lower for marker in video_markers)
                        )
                        if is_facebook_video:
                            preview_urls = _facebook_video_thumbnail_urls(facebook_page_html)
                            if not preview_urls:
                                preview_urls = _facebook_og_image_urls(facebook_page_html)
                            preview_urls = preview_urls[:3]
                            diagnostics["facebook_video_preview_candidates"] = len(preview_urls)
                            diagnostics["facebook_video_preview_samples"] = preview_urls
                            diagnostics["facebook_video_page_requires_login"] = (
                                "/login" in (post_response.url or "").lower()
                                or "log in or sign up" in _facebook_page_title(facebook_page_html).lower()
                            )
                            diagnostics["facebook_video_native_download_attempted"] = bool(download_dir)
                            # Keep the original Facebook cover, then try yt-dlp's
                            # Facebook extractor to download the actual video locally.
                            # This path is isolated from normal photo posts/albums.
                            if download_dir:
                                try:
                                    import os
                                    import yt_dlp
                                    facebook_video_dir = os.path.join(download_dir, "facebook")
                                    os.makedirs(facebook_video_dir, exist_ok=True)
                                    ydl_options = {
                                        "quiet": True,
                                        "no_warnings": True,
                                        "noplaylist": True,
                                        "format": "best[ext=mp4]/best",
                                        "socket_timeout": 30,
                                        "retries": 2,
                                        "fragment_retries": 2,
                                        "max_filesize": 100 * 1024 * 1024,
                                        "outtmpl": os.path.join(facebook_video_dir, "facebook-%(id)s.%(ext)s"),
                                        "overwrites": True,
                                        "continuedl": False,
                                        "nopart": True,
                                    }
                                    with yt_dlp.YoutubeDL(ydl_options) as ydl:
                                        # Keep the recovered post permalink as the primary source.
                                        # Facebook may redirect it to a generic /watch/ page and
                                        # strip the video identity; retry with the recovered ID
                                        # explicitly encoded as /watch/?v=<id> instead.
                                        import re
                                        from urllib.parse import urlsplit, parse_qs
                                        video_inputs = [url]
                                        source_parts = urlsplit(url)
                                        source_path = source_parts.path or ""
                                        video_id_match = re.search(
                                            r"/(?:videos?|reel)/(\d+)(?:/|$)",
                                            source_path, re.I,
                                        )
                                        if not video_id_match:
                                            source_query = parse_qs(source_parts.query)
                                            source_video_ids = (
                                                source_query.get("v")
                                                or source_query.get("video_id")
                                                or []
                                            )
                                            if source_video_ids and str(source_video_ids[0]).isdigit():
                                                video_id = str(source_video_ids[0])
                                            else:
                                                video_id = ""
                                        else:
                                            video_id = video_id_match.group(1)
                                        if video_id:
                                            diagnostics["facebook_video_id_preserved"] = video_id
                                            for video_host in ("www.facebook.com", "m.facebook.com"):
                                                video_inputs.append(
                                                    "https://{}/watch/?v={}".format(
                                                        video_host, video_id
                                                    )
                                                )
                                        # De-duplicate while preserving the exact attempt order.
                                        video_inputs = list(dict.fromkeys(video_inputs))
                                        diagnostics["facebook_video_input_candidates"] = video_inputs
                                        video_info = None
                                        video_attempt_errors = []
                                        for video_input in video_inputs:
                                            try:
                                                video_info = ydl.extract_info(
                                                    video_input, download=True
                                                )
                                                diagnostics["facebook_video_input_used"] = video_input
                                                break
                                            except Exception as video_input_error:
                                                video_attempt_errors.append({
                                                    "url": video_input,
                                                    "error": "{}: {}".format(
                                                        type(video_input_error).__name__,
                                                        str(video_input_error)[:180],
                                                    ),
                                                })
                                        diagnostics["facebook_video_input_attempt_errors"] = (
                                            video_attempt_errors
                                        )
                                        if video_info is None:
                                            raise RuntimeError(
                                                "All Facebook video URL variants failed"
                                            )
                                        downloaded_path = ""
                                        for requested in (video_info or {}).get("requested_downloads") or []:
                                            requested_path = requested.get("filepath") or requested.get("_filename")
                                            if requested_path and os.path.isfile(requested_path):
                                                downloaded_path = requested_path
                                                break
                                        if not downloaded_path and video_info:
                                            prepared_path = ydl.prepare_filename(video_info)
                                            if os.path.isfile(prepared_path):
                                                downloaded_path = prepared_path
                                    if downloaded_path and os.path.getsize(downloaded_path) >= 1024:
                                        diagnostics["extraction_method"] = "facebook_video_cover_plus_yt_dlp_frames"
                                        diagnostics["facebook_video_extractor"] = (video_info or {}).get("extractor_key", "")
                                        diagnostics["facebook_video_downloaded_bytes"] = os.path.getsize(downloaded_path)
                                        diagnostics["facebook_video_file"] = True
                                        return _result(
                                            urls=preview_urls,
                                            video_file=downloaded_path,
                                            diagnostics=diagnostics,
                                        )
                                    diagnostics["facebook_video_download_error"] = (
                                        "yt-dlp did not produce a valid local Facebook video file"
                                    )
                                except Exception as video_error:
                                    diagnostics["facebook_video_download_error"] = (
                                        "{}: {}".format(type(video_error).__name__, str(video_error)[:240])
                                    )
                            diagnostics["extraction_method"] = "facebook_video_cover_only_fallback"
                            diagnostics["facebook_video_preview_only_mode"] = True
                            if preview_urls:
                                return _result(urls=preview_urls, diagnostics=diagnostics)
                            diagnostics["facebook_video_preview_error"] = (
                                "Facebook did not expose a video preview image in the fetched page"
                            )
                            return _result(
                                error="لم يعرض فيسبوك صورة معاينة الفيديو في الصفحة المتاحة؛ قد يتطلب المنشور تسجيل الدخول.",
                                diagnostics=diagnostics,
                            )

                        # Shared group posts may wrap another public post in
                        # Relay's attached_story object. Prefer that nested
                        # story's Photo nodes before gallery-dl sees the outer
                        # group permalink. This branch is deliberately limited
                        # to group permalinks and leaves direct posts unchanged.
                        _nested_group_match = re.search(
                            r"/groups/\d+/(?:permalink|posts)/\d+",
                            _urlparse(url).path,
                            _fb_re.I,
                        )
                        diagnostics["facebook_nested_attached_story_checked"] = bool(
                            _nested_group_match
                        )
                        if _nested_group_match and facebook_page_html:
                            _nested_images, _nested_stats = (
                                _facebook_attached_story_image_urls(facebook_page_html)
                            )
                            diagnostics.update(_nested_stats)
                            if _nested_images:
                                diagnostics["extraction_method"] = (
                                    "facebook_group_nested_attached_story"
                                )
                                diagnostics["facebook_fallback_image_scope"] = (
                                    "nested_attached_story_only"
                                )
                                diagnostics["facebook_nested_post_image_count"] = len(
                                    _nested_images
                                )
                                post_response.close()
                                return _result(
                                    urls=_nested_images,
                                    diagnostics=diagnostics,
                                )
                            # The public HTML experiment confirmed that, for some
                            # shared group posts, og:image points to the embedded
                            # post photo (not the group cover). Use this narrowly
                            # scoped metadata only after attached_story yielded
                            # nothing; never fall back to arbitrary page CDN assets.
                            _group_og_images = _facebook_og_image_urls(facebook_page_html)
                            diagnostics["facebook_group_og_image_count"] = len(
                                _group_og_images
                            )
                            diagnostics["facebook_group_og_image_samples"] = (
                                _group_og_images[:4]
                            )
                            if _group_og_images:
                                diagnostics["extraction_method"] = (
                                    "facebook_group_post_og_image"
                                )
                                diagnostics["facebook_fallback_image_scope"] = (
                                    "verified_group_post_og_metadata"
                                )
                                post_response.close()
                                return _result(
                                    urls=_group_og_images[:4],
                                    diagnostics=diagnostics,
                                )
                    post_response.close()
                except requests.RequestException as post_error:
                    diagnostics["facebook_post_fetch_error"] = str(post_error)[:180]
        except requests.RequestException as exc:
            return _result(
                error="تعذر فتح رابط المشاركة وتحويله إلى الصفحة الأصلية: {}".format(exc),
                diagnostics=diagnostics,
            )

    # Shared Facebook group links can resolve to the group landing URL instead
    # of a supported post permalink. Extract large content photos from the fetched
    # group HTML before passing that unsupported URL to gallery-dl.
    try:
        from urllib.parse import urlparse
        group_parts = urlparse(url)
        is_group_landing = (
            (group_parts.hostname or "").lower().endswith("facebook.com")
            and bool(__import__("re").match(
                r"^/groups/\d+/?$", group_parts.path, __import__("re").I
            ))
            and "facebook.com/share/" in diagnostics.get("input_url", "").lower()
        )
        if is_group_landing and facebook_page_html:
            group_candidates = _facebook_page_image_urls(facebook_page_html)
            diagnostics["facebook_group_images_before_filter"] = len(group_candidates)
            diagnostics["facebook_group_image_samples"] = group_candidates[:8]
            group_images, group_filter = _facebook_large_image_urls(group_candidates)
            diagnostics["facebook_group_images_after_filter"] = len(group_images)
            diagnostics["facebook_group_image_filter"] = group_filter
            diagnostics["extraction_method"] = "facebook_shared_group_post_images"
            if group_images:
                return _result(urls=group_images, diagnostics=diagnostics)
            diagnostics["facebook_group_fallback_error"] = (
                "No large Facebook content photos were exposed in the group page HTML"
            )
    except Exception as group_error:
        diagnostics["facebook_group_fallback_error"] = "{}: {}".format(
            type(group_error).__name__, group_error
        )

    # Facebook Marketplace listings are not supported by gallery-dl.
    # Read the listing page directly and return only large content-photo renditions.
    try:
        from urllib.parse import urlparse
        marketplace_parts = urlparse(url)
        is_marketplace_item = (
            (marketplace_parts.hostname or "").lower().endswith("facebook.com")
            and bool(__import__("re").search(
                r"^/marketplace/item/\d+/?$", marketplace_parts.path, __import__("re").I
            ))
        )
        if is_marketplace_item:
            marketplace_headers = {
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
            # Marketplace sometimes rejects shared/tracking query parameters or
            # the desktop host. Retry the same item path on mobile hosts.
            from urllib.parse import urlunsplit
            marketplace_hosts = ["www.facebook.com", "m.facebook.com",
                                 "mbasic.facebook.com", "touch.facebook.com"]
            marketplace_attempts = []
            marketplace_response = None
            clean_item_url = urlunsplit((
                marketplace_parts.scheme or "https", "www.facebook.com",
                marketplace_parts.path, "", ""
            ))
            marketplace_candidates = [clean_item_url]
            marketplace_candidates.extend(
                urlunsplit(("https", host, marketplace_parts.path, "", ""))
                for host in marketplace_hosts[1:]
            )
            marketplace_candidates.append(url)
            for candidate_url in marketplace_candidates:
                try:
                    candidate_response = requests.get(
                        candidate_url, allow_redirects=True, timeout=15,
                        headers=marketplace_headers
                    )
                    candidate_type = candidate_response.headers.get("Content-Type", "")
                    marketplace_attempts.append({
                        "host": urlparse(candidate_url).hostname,
                        "status": candidate_response.status_code,
                        "content_type": candidate_type,
                        "final_url": candidate_response.url,
                    })
                    if marketplace_response is not None:
                        marketplace_response.close()
                    marketplace_response = candidate_response
                    if candidate_response.status_code < 400 and "html" in candidate_type.lower():
                        break
                except requests.RequestException as attempt_error:
                    marketplace_attempts.append({
                        "host": urlparse(candidate_url).hostname,
                        "error": str(attempt_error)[:160],
                    })
            if marketplace_response is None:
                raise requests.RequestException("All Marketplace page attempts failed")
            diagnostics["facebook_marketplace_attempts"] = marketplace_attempts
            diagnostics["facebook_marketplace_http_status"] = marketplace_response.status_code
            diagnostics["facebook_marketplace_final_url"] = marketplace_response.url
            diagnostics["http_status"] = marketplace_response.status_code
            diagnostics["content_type"] = marketplace_response.headers.get("Content-Type", "")
            if (marketplace_response.status_code < 400
                    and "html" in diagnostics["content_type"].lower()):
                marketplace_html = marketplace_response.text[:1500000]
                diagnostics["page_title"] = _facebook_page_title(marketplace_html)[:180]
                diagnostics["facebook_marketplace_html_length"] = len(marketplace_html)
                diagnostics["facebook_marketplace_requires_login"] = (
                    "/login" in (marketplace_response.url or "").lower()
                    or "log in or sign up" in diagnostics["page_title"].lower()
                )
                candidates = _facebook_page_image_urls(marketplace_html)
                diagnostics["facebook_marketplace_images_before_filter"] = len(candidates)
                diagnostics["facebook_marketplace_image_samples"] = candidates[:8]
                diagnostics["facebook_marketplace_embedded_image_url_count"] = len(candidates)
                # Marketplace serves listing-gallery photos in 535x535 renditions;
                # keep these product photos while still rejecting small UI/avatar assets.
                large_images, filter_stats = _facebook_large_image_urls(
                    candidates, min_side=500
                )
                filter_stats["marketplace_minimum_side_px"] = 500
                diagnostics["facebook_marketplace_images_after_filter"] = len(large_images)
                diagnostics["facebook_marketplace_image_filter"] = filter_stats
                diagnostics["extraction_method"] = "facebook_marketplace_listing_images"
                marketplace_response.close()
                if large_images:
                    return _result(urls=large_images, diagnostics=diagnostics)
                return _result(
                    error=(
                        "لم يعرض فيسبوك صورًا كبيرة لسلعة Marketplace في الصفحة المتاحة؛ "
                        "قد يتطلب الإعلان تسجيل الدخول أو تحميل الصور داخل التطبيق."
                    ),
                    diagnostics=diagnostics,
                )
            marketplace_response.close()
            return _result(
                error="تعذر فتح صفحة سلعة Facebook Marketplace أو أن الصفحة لا تعرض HTML.",
                diagnostics=diagnostics,
            )
    except requests.RequestException as marketplace_error:
        diagnostics["facebook_marketplace_error"] = str(marketplace_error)[:220]
        return _result(
            error="تعذر جلب صور إعلان Facebook Marketplace: {}".format(marketplace_error),
            diagnostics=diagnostics,
        )
    except Exception as marketplace_error:
        diagnostics["facebook_marketplace_error"] = "{}: {}".format(
            type(marketplace_error).__name__, marketplace_error
        )
        return _result(
            error="حدث خطأ أثناء تحليل إعلان Facebook Marketplace.",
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

    # Use yt-dlp for TikTok, YouTube and Instagram Reels.
    # Instagram photo posts/carousels continue through gallery-dl so every
    # image in a multi-photo post can be returned instead of only one item.
    try:
        from urllib.parse import urlsplit
        input_host = (urlsplit(url).hostname or "").lower()
        input_path = urlsplit(url).path.lower()
        is_tiktok_url = (
            input_host == "tiktok.com" or input_host.endswith(".tiktok.com")
            or input_host == "tiktokv.com" or input_host.endswith(".tiktokv.com")
        )
        is_youtube_url = (
            input_host in ("youtube.com", "www.youtube.com", "m.youtube.com",
                           "music.youtube.com", "youtu.be", "www.youtu.be",
                           "youtube-nocookie.com", "www.youtube-nocookie.com")
            or input_host.endswith(".youtube.com")
        )
        is_instagram_url = (
            input_host in ("instagram.com", "www.instagram.com", "m.instagram.com")
            or input_host.endswith(".instagram.com")
        )
        is_instagram_video_url = (
            is_instagram_url and (
                input_path.startswith("/reel/")
                or input_path.startswith("/reels/")
                or input_path.startswith("/tv/")
            )
        )
    except Exception:
        is_tiktok_url = False
        is_youtube_url = False
        is_instagram_url = False
        is_instagram_video_url = False

    # Instagram photo posts: try the public post page, then its public embed page.
    # The embed endpoint can expose media metadata even when the regular page is
    # only a generic login shell. No private/session-only endpoints are used here.
    if is_instagram_url and input_path.startswith("/p/"):
        try:
            from urllib.parse import urlsplit, urlunsplit
            parts = urlsplit(url)
            shortcode = parts.path.strip("/").split("/")[-1]
            public_post_url = "https://www.instagram.com/p/{}/".format(shortcode)
            embed_url = "https://www.instagram.com/p/{}/embed/".format(shortcode)
            instagram_headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Linux; Android 15; SM-G9910) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,ar;q=0.7",
                "Cache-Control": "no-cache",
                "Referer": "https://www.instagram.com/",
            }
            # Establish an anonymous public-web session first. Instagram may
            # return a generic login shell to a first isolated request, while
            # the browser obtains anonymous cookies from the homepage before
            # opening a public post. This does not use account credentials or
            # private/session-only endpoints.
            instagram_session = requests.Session()
            homepage_response = instagram_session.get(
                "https://www.instagram.com/",
                allow_redirects=True, timeout=18,
                headers=instagram_headers,
            )
            diagnostics["instagram_homepage_http_status"] = homepage_response.status_code
            diagnostics["instagram_homepage_final_url"] = homepage_response.url
            diagnostics["instagram_anonymous_cookie_count"] = len(instagram_session.cookies)
            homepage_response.close()

            for attempt_name, attempt_url in (
                ("page", public_post_url),
                ("embed", embed_url),
            ):
                instagram_response = instagram_session.get(
                    attempt_url, allow_redirects=True, timeout=18,
                    headers=instagram_headers,
                )
                prefix = "instagram_{}_".format(attempt_name)
                diagnostics[prefix + "http_status"] = instagram_response.status_code
                diagnostics[prefix + "content_type"] = instagram_response.headers.get("Content-Type", "")
                diagnostics[prefix + "final_url"] = instagram_response.url
                if (instagram_response.status_code < 400
                        and "html" in diagnostics[prefix + "content_type"].lower()):
                    instagram_html = instagram_response.text[:1800000]
                    diagnostics[prefix + "html_length"] = len(instagram_html)
                    instagram_images, instagram_page_stats = _instagram_post_image_urls(instagram_html)
                    diagnostics.update({
                        prefix + key[len("instagram_html"):]: value
                        for key, value in instagram_page_stats.items()
                    })
                    diagnostics[prefix + "image_count"] = len(instagram_images)
                    if attempt_name == "page":
                        diagnostics["instagram_page_title"] = _facebook_page_title(instagram_html)[:180]
                        diagnostics["instagram_page_image_count"] = len(instagram_images)
                    if instagram_images:
                        diagnostics["extraction_method"] = (
                            "instagram_public_post_html_images" if attempt_name == "page"
                            else "instagram_public_embed_html_images"
                        )
                        diagnostics["instagram_image_count"] = len(instagram_images)
                        instagram_response.close()
                        return _result(urls=instagram_images, diagnostics=diagnostics)
                instagram_response.close()
        except Exception as instagram_page_error:
            diagnostics["instagram_page_error"] = "{}: {}".format(
                type(instagram_page_error).__name__, str(instagram_page_error)[:200]
            )

    if is_tiktok_url or is_youtube_url or is_instagram_url:
        try:
            import yt_dlp
            import os
            platform = ("youtube" if is_youtube_url else
                        "instagram" if is_instagram_url else "tiktok")
            ydl_options = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "skip_download": not bool(download_dir),
                # Prefer a progressive MP4 that Android can decode without ffmpeg.
                "format": "best[ext=mp4][acodec!=none]/best[ext=mp4]/best",
                "socket_timeout": 30,
                "retries": 2,
                "fragment_retries": 2,
            }
            if download_dir:
                os.makedirs(download_dir, exist_ok=True)
                ydl_options.update({
                    "outtmpl": os.path.join(download_dir, platform + "-%(id)s.%(ext)s"),
                    "overwrites": True,
                    "continuedl": False,
                    "nopart": True,
                })
            # YouTube Shorts can expose different playable formats to each
            # YouTube player client. Try several independent clients and finish
            # with the broadest selector; keep a progressive A/V format preferred
            # so Android can decode the downloaded file without an ffmpeg merge.
            if is_youtube_url:
                attempts = [
                    ({}, ydl_options["format"]),
                    # Try current non-PO-token clients before legacy clients.
                    # yt-dlp's maintained defaults currently center on TV Samsung
                    # and VisionOS; older "tv" can return only a reload error.
                    ({"youtube": {"player_client": ["tv_samsung"]}}, "best[ext=mp4]/best"),
                    ({"youtube": {"player_client": ["visionos"]}}, "best[ext=mp4]/best"),
                    ({"youtube": {"player_client": ["tv_simply"]}}, "best[ext=mp4]/best"),
                    ({"youtube": {"player_client": ["android_vr"]}}, "best[ext=mp4]/best"),
                    # Embedded is a limited fallback: it only exposes videos
                    # that YouTube permits to be embedded.
                    ({"youtube": {"player_client": ["web_embedded"]}}, "best[ext=mp4]/best"),
                    ({"youtube": {"player_client": ["web_safari"]}}, "best[ext=mp4]/best"),
                    ({"youtube": {"player_client": ["ios"]}}, "best[ext=mp4]/best"),
                    ({"youtube": {"player_client": ["android"]}}, "best"),
                    ({"youtube": {"player_client": ["mweb"]}}, "best"),
                ]
            else:
                attempts = [({}, ydl_options["format"])]
            info = None
            last_ytdlp_error = None
            ytdlp_attempt_diagnostics = []
            for extractor_args, format_selector in attempts:
                attempt_options = dict(ydl_options)
                attempt_options["format"] = format_selector
                if extractor_args:
                    attempt_options["extractor_args"] = extractor_args
                client_names = (
                    extractor_args.get("youtube", {}).get("player_client", [])
                    if extractor_args else ["default"]
                )
                try:
                    with yt_dlp.YoutubeDL(attempt_options) as ydl:
                        info = ydl.extract_info(url, download=bool(download_dir))
                    ytdlp_attempt_diagnostics.append({
                        "player_client": ",".join(client_names),
                        "format_selector": format_selector,
                        "result": "success" if info else "empty",
                    })
                    if info:
                        break
                except Exception as attempt_error:
                    last_ytdlp_error = attempt_error
                    error_text = str(attempt_error).lower()
                    ytdlp_attempt_diagnostics.append({
                        "player_client": ",".join(client_names),
                        "format_selector": format_selector,
                        "error": str(attempt_error)[:180],
                    })
                    # Only retry format/client negotiation failures. Do not
                    # repeat downloads for unrelated network or access errors.
                    # YouTube sometimes returns a transient "page needs to be
                    # reloaded" response for one player client. Treat it as a
                    # client-negotiation failure and continue through the remaining
                    # independent clients instead of aborting after the default one.
                    retryable_youtube_errors = (
                        "requested format is not available",
                        "no video formats found",
                        "format is not available",
                        "no formats found",
                        "page needs to be reloaded",
                        "please reload",
                        "reload the page",
                        "player response",
                        "unable to extract",
                    )
                    if not (is_youtube_url and any(
                            marker in error_text for marker in retryable_youtube_errors
                    )) and not (
                            "requested format is not available" in error_text
                            or "no video formats found" in error_text
                            or "format is not available" in error_text
                            or "no formats found" in error_text):
                        raise
            if is_youtube_url:
                try:
                    diagnostics["yt_dlp_version"] = getattr(yt_dlp.version, "__version__", "unknown")
                except Exception:
                    diagnostics["yt_dlp_version"] = "unknown"
                diagnostics["yt_dlp_player_client_attempts"] = ytdlp_attempt_diagnostics
            if not info and last_ytdlp_error:
                raise last_ytdlp_error
            if info:
                # Instagram /p/ posts and carousels: try yt-dlp's public
                # webpage extractor before gallery-dl's API-based route.
                # Return every image entry when the extractor exposes them.
                if is_instagram_url and not is_instagram_video_url:
                    instagram_images = []
                    instagram_entries = info.get("entries") or [info]
                    for entry in instagram_entries:
                        if not isinstance(entry, dict):
                            continue
                        candidates = []
                        entry_url = entry.get("url")
                        entry_ext = (entry.get("ext") or "").lower()
                        if entry_url and entry_ext in ("jpg", "jpeg", "png", "webp", "avif"):
                            candidates.append(entry_url)
                        for thumbnail in sorted(
                                entry.get("thumbnails") or [],
                                key=lambda item: (item.get("preference") or 0,
                                                  item.get("width") or 0),
                                reverse=True):
                            thumb_url = thumbnail.get("url")
                            if thumb_url and thumb_url not in candidates:
                                candidates.append(thumb_url)
                        main_thumbnail = entry.get("thumbnail")
                        if main_thumbnail and main_thumbnail not in candidates:
                            candidates.insert(0, main_thumbnail)
                        for candidate in candidates:
                            if candidate.startswith(("https://", "http://")) and candidate not in instagram_images:
                                instagram_images.append(candidate)
                    if instagram_images:
                        diagnostics["extraction_method"] = "yt_dlp_instagram_post_images"
                        diagnostics["instagram_image_count"] = len(instagram_images)
                        diagnostics["instagram_entry_count"] = len(instagram_entries)
                        diagnostics["yt_dlp_extractor"] = info.get("extractor_key", "")
                        diagnostics["yt_dlp_post_id"] = info.get("id", "")
                        return _result(urls=instagram_images, diagnostics=diagnostics)

                cover_urls = []
                if is_youtube_url or is_instagram_video_url:
                    # Keep the platform's original thumbnail/cover ahead of extracted frames.
                    for thumbnail in sorted(
                            info.get("thumbnails") or [],
                            key=lambda item: (item.get("preference") or 0,
                                              item.get("width") or 0,
                                              item.get("height") or 0),
                            reverse=True):
                        image_url = thumbnail.get("url")
                        if image_url and image_url not in cover_urls:
                            cover_urls.append(image_url)
                    main_thumbnail = info.get("thumbnail")
                    if main_thumbnail and main_thumbnail not in cover_urls:
                        cover_urls.insert(0, main_thumbnail)
                    cover_urls = cover_urls[:3]

                if download_dir:
                    downloaded_path = ""
                    for requested in info.get("requested_downloads") or []:
                        requested_path = requested.get("filepath") or requested.get("_filename")
                        if requested_path and os.path.isfile(requested_path):
                            downloaded_path = requested_path
                            break
                    if not downloaded_path:
                        prepared_path = ydl.prepare_filename(info)
                        if os.path.isfile(prepared_path):
                            downloaded_path = prepared_path
                    if downloaded_path:
                        downloaded_size = os.path.getsize(downloaded_path)
                        diagnostics["extraction_method"] = "yt_dlp_" + platform + "_native_download"
                        diagnostics["yt_dlp_extractor"] = info.get("extractor_key", "")
                        diagnostics["yt_dlp_video_id"] = info.get("id", "")
                        diagnostics["video_platform"] = platform
                        diagnostics["yt_dlp_downloaded_bytes"] = downloaded_size
                        if downloaded_size >= 1024:
                            return _result(
                                urls=cover_urls,
                                video_file=downloaded_path,
                                diagnostics=diagnostics,
                            )
                        diagnostics["yt_dlp_error"] = "Downloaded video file is unexpectedly small"
                    else:
                        diagnostics["yt_dlp_error"] = "yt-dlp completed without a local video file"

                video_candidates = []
                for media in info.get("requested_formats") or []:
                    media_url = media.get("url")
                    if media_url and media_url not in video_candidates:
                        video_candidates.append(media_url)
                direct_url = info.get("url")
                if direct_url and direct_url not in video_candidates:
                    video_candidates.insert(0, direct_url)
                for media in reversed(info.get("formats") or []):
                    if media.get("vcodec") == "none":
                        continue
                    media_url = media.get("url")
                    if media_url and media_url not in video_candidates:
                        video_candidates.append(media_url)
                if video_candidates:
                    diagnostics["extraction_method"] = "yt_dlp_" + platform + "_direct_media"
                    diagnostics["yt_dlp_video_url_count"] = len(video_candidates)
                    diagnostics["yt_dlp_extractor"] = info.get("extractor_key", "")
                    diagnostics["yt_dlp_video_id"] = info.get("id", "")
                    diagnostics["yt_dlp_cover_count"] = len(cover_urls)
                    diagnostics["video_platform"] = platform
                    return _result(
                        urls=cover_urls,
                        videos=video_candidates,
                        video_headers=info.get("http_headers") or {},
                        diagnostics=diagnostics,
                    )
            diagnostics["yt_dlp_error"] = platform + " extractor returned no playable video"
        except Exception as ytdlp_error:
            diagnostics["yt_dlp_error"] = "{}: {}".format(
                type(ytdlp_error).__name__, str(ytdlp_error)[:240]
            )

    stdout = _Capture()
    stderr = _Capture()
    old_argv = sys.argv[:]
    try:
        # TikTok: retrieve the actual video stream so Android can generate
        # representative frames locally. Other extractors keep their normal flow.
        argv = ["gallery-dl", "--get-urls", "--no-colors"]
        is_tiktok = False
        try:
            from urllib.parse import urlsplit
            input_host = (urlsplit(url).hostname or "").lower()
        except Exception:
            input_host = ""
        if pinterest_input:
            # A single-pin lookup needs only one Pinterest API request.
            # Avoid long default retry/backoff delays when Pinterest is slow.
            argv.extend([
                "--option", "extractor.pinterest.timeout=20",
                "--option", "extractor.pinterest.retries=1",
                "--option", "extractor.pinterest.sleep-request=0",
                "--option", "extractor.pinterest.sleep-retries=0",
            ])
        if (input_host == "tiktok.com" or input_host.endswith(".tiktok.com")
                or input_host == "tiktokv.com" or input_host.endswith(".tiktokv.com")):
            is_tiktok = True
            argv.extend([
                "--option", "extractor.tiktok.videos=all",
                "--option", "extractor.tiktok.audio=false",
                "--option", "extractor.tiktok.covers=false",
            ])
        argv.append(url)
        sys.argv = argv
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

        if pinterest_input:
            # Pinterest may return progressive media or an HLS playlist marked by gallery-dl as ytdl:.
            import os
            pinterest_images = []
            pinterest_videos = []
            hls_candidates = []
            for line in output_lines:
                value = line.strip()
                if value.startswith("ytdl:"):
                    stream_url = value[5:].strip()
                    parsed_stream = urlparse(stream_url)
                    stream_host = (parsed_stream.hostname or "").lower()
                    if (parsed_stream.scheme in ("http", "https")
                            and (stream_host == "pinimg.com" or stream_host.endswith(".pinimg.com"))
                            and parsed_stream.path.lower().endswith(".m3u8")
                            and stream_url not in hls_candidates):
                        hls_candidates.append(stream_url)
            for candidate in found:
                parsed_candidate = urlparse(candidate)
                candidate_host = (parsed_candidate.hostname or "").lower()
                candidate_path = parsed_candidate.path.lower()
                on_pinterest_cdn = (
                    parsed_candidate.scheme in ("http", "https")
                    and (candidate_host == "pinimg.com" or candidate_host.endswith(".pinimg.com"))
                )
                if not on_pinterest_cdn:
                    continue
                if re.search(r"\.(?:jpe?g|png|webp|avif)(?:$|/)", candidate_path):
                    if candidate not in pinterest_images:
                        pinterest_images.append(candidate)
                elif re.search(r"\.(?:mp4|m4v|mov|webm)(?:$|/)", candidate_path):
                    if candidate not in pinterest_videos:
                        pinterest_videos.append(candidate)

            diagnostics["pinterest_hls_candidate_count"] = len(hls_candidates)
            if hls_candidates and download_dir:
                try:
                    from urllib.parse import urljoin
                    os.makedirs(download_dir, exist_ok=True)
                    hls_headers = {
                        "Referer": "https://www.pinterest.com/",
                        "User-Agent": "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36",
                    }
                    last_hls_error = None
                    hls_total_retries = 0

                    def _pinterest_hls_fetch_bytes(resource_url, timeout=30, retries=4):
                        # Pinterest CDN may close a long response mid-transfer.
                        # Stream in bounded chunks and retry the whole resource;
                        # never leave a partially downloaded segment in the output.
                        last_error = None
                        for fetch_attempt in range(retries):
                            response = None
                            try:
                                response = requests.get(
                                    resource_url, headers=hls_headers, timeout=timeout,
                                    stream=True
                                )
                                response.raise_for_status()
                                chunks = bytearray()
                                for chunk in response.iter_content(chunk_size=256 * 1024):
                                    if chunk:
                                        chunks.extend(chunk)
                                if not chunks:
                                    raise RuntimeError("Pinterest HLS resource was empty")
                                return bytes(chunks), (response.url or resource_url), fetch_attempt
                            except Exception as fetch_error:
                                last_error = fetch_error
                                if fetch_attempt + 1 < retries:
                                    import time
                                    time.sleep(0.4 * (fetch_attempt + 1))
                            finally:
                                if response is not None:
                                    response.close()
                        raise last_error or RuntimeError("Pinterest HLS resource download failed")

                    for hls_index, hls_url in enumerate(hls_candidates):
                        hls_path = ""
                        try:
                            playlist_data, playlist_url, retries_used = _pinterest_hls_fetch_bytes(
                                hls_url, timeout=35
                            )
                            hls_total_retries += retries_used
                            playlist_text = playlist_data.decode("utf-8", errors="replace")

                            # Resolve master playlists to their highest-bandwidth variant.
                            if "#EXT-X-STREAM-INF" in playlist_text:
                                lines = [line.strip() for line in playlist_text.splitlines()]
                                variants = []
                                for line_index, line in enumerate(lines):
                                    if line.startswith("#EXT-X-STREAM-INF:"):
                                        bandwidth_match = re.search(r"(?:AVERAGE-)?BANDWIDTH=(\d+)", line)
                                        next_uri = next(
                                            (item for item in lines[line_index + 1:]
                                             if item and not item.startswith("#")),
                                            ""
                                        )
                                        if next_uri:
                                            variants.append((
                                                int(bandwidth_match.group(1)) if bandwidth_match else 0,
                                                urljoin(playlist_url, next_uri)
                                            ))
                                if not variants:
                                    raise RuntimeError("HLS master playlist contains no variants")
                                hls_url = max(variants, key=lambda item: item[0])[1]
                                playlist_data, playlist_url, retries_used = _pinterest_hls_fetch_bytes(
                                    hls_url, timeout=35
                                )
                                hls_total_retries += retries_used
                                playlist_text = playlist_data.decode("utf-8", errors="replace")

                            if "#EXTM3U" not in playlist_text:
                                raise RuntimeError("Pinterest returned an invalid HLS playlist")

                            if re.search(r"#EXT-X-KEY:.*METHOD=(?!NONE)", playlist_text):
                                raise RuntimeError("Encrypted HLS playlist is not supported by the Android downloader")

                            segment_urls = [
                                urljoin(playlist_url, line.strip())
                                for line in playlist_text.splitlines()
                                if line.strip() and not line.strip().startswith("#")
                            ]
                            map_match = re.search(r'#EXT-X-MAP:.*?URI="([^"]+)"', playlist_text)
                            init_url = urljoin(playlist_url, map_match.group(1)) if map_match else ""
                            if not segment_urls:
                                raise RuntimeError("HLS playlist contains no media segments")
                            if len(segment_urls) > 1000:
                                raise RuntimeError("HLS playlist has too many media segments")

                            extension = ".mp4" if init_url else ".ts"
                            hls_path = os.path.join(
                                download_dir, "pinterest-hls-{}{}".format(hls_index, extension)
                            )
                            total_bytes = 0
                            with open(hls_path, "wb") as output_file:
                                if init_url:
                                    init_data, _, retries_used = _pinterest_hls_fetch_bytes(
                                        init_url, timeout=40
                                    )
                                    hls_total_retries += retries_used
                                    output_file.write(init_data)
                                    total_bytes += len(init_data)

                                # Download sequentially in playlist order. This is more
                                # reliable on mobile networks and prevents concurrent
                                # CDN connections from being cut off.
                                for segment_index, segment_url in enumerate(segment_urls):
                                    segment_data, _, retries_used = _pinterest_hls_fetch_bytes(
                                        segment_url, timeout=40
                                    )
                                    hls_total_retries += retries_used
                                    output_file.write(segment_data)
                                    total_bytes += len(segment_data)

                            if total_bytes >= 1024:
                                diagnostics["extraction_method"] = "pinterest_hls_segment_download"
                                diagnostics["pinterest_hls_downloaded_bytes"] = total_bytes
                                diagnostics["pinterest_hls_segment_count"] = len(segment_urls)
                                diagnostics["pinterest_hls_retry_count"] = hls_total_retries
                                diagnostics["pinterest_hls_file_ext"] = extension
                                diagnostics["extracted_image_count"] = len(pinterest_images)
                                diagnostics["image_url_valid"] = bool(pinterest_images)
                                diagnostics["extracted_video_count"] = 1
                                diagnostics["video_url_valid"] = True
                                diagnostics["stdout_sample"] = [
                                    line.strip()[:220] for line in output_lines[:5]
                                ]
                                return _result(
                                    urls=pinterest_images,
                                    video_file=hls_path,
                                    code=code,
                                    diagnostics=diagnostics,
                                )
                            raise RuntimeError("Downloaded HLS file is unexpectedly small")
                        except Exception as hls_error:
                            last_hls_error = "{}: {}".format(
                                type(hls_error).__name__, str(hls_error)[:180]
                            )
                            if hls_path and os.path.isfile(hls_path):
                                try:
                                    os.remove(hls_path)
                                except Exception:
                                    pass
                    diagnostics["pinterest_hls_error"] = last_hls_error or "HLS download failed"
                except Exception as hls_setup_error:
                    diagnostics["pinterest_hls_error"] = "{}: {}".format(
                        type(hls_setup_error).__name__, str(hls_setup_error)[:180]
                    )

            diagnostics["stdout_sample"] = [
                (line.strip()[:220] if not line.strip().startswith(("http://", "https://"))
                 else "{}://{}{}".format(urlsplit(line.strip()).scheme,
                                         urlsplit(line.strip()).netloc,
                                         urlsplit(line.strip()).path)[:220])
                for line in output_lines[:5]
            ]
            diagnostics["extracted_image_count"] = len(pinterest_images)
            diagnostics["image_url_valid"] = bool(pinterest_images)
            diagnostics["extracted_video_count"] = len(pinterest_videos)
            diagnostics["video_url_valid"] = bool(pinterest_videos)
            diagnostics["pinterest_rejected_output_count"] = (
                len(found) - len(pinterest_images) - len(pinterest_videos)
            )
            if pinterest_images or pinterest_videos:
                diagnostics["extraction_method"] = "pinterest_pinimg_media_urls"
                return _result(
                    urls=pinterest_images,
                    videos=pinterest_videos,
                    code=code,
                    diagnostics=diagnostics,
                )
            error_message = (
                "عثر Pinterest على بث HLS لكن تعذر تنزيله."
                if hls_candidates else
                "لم يُرجع Pinterest رابط صورة أو فيديو صالحاً من نطاق pinimg.com."
            )
            return _result(error=error_message, code=code, diagnostics=diagnostics)

        if not found:
            message = stderr.getvalue().strip() or (
                "لم يُرجع gallery-dl روابط صور. قد تكون الصفحة محمية أو تتطلب تسجيل الدخول."
            )
            from urllib.parse import urlsplit as _urlsplit
            _facebook_path = _urlsplit(url).path.lower()
            _is_group_permalink = (
                "/groups/" in _facebook_path and "/permalink/" in _facebook_path
            )
            _is_known_facebook_photo_failure = (
                "KeyError - 'fbid'" in message
                or "KeyError: 'fbid'" in message
                or (_is_group_permalink and "HttpError" in message
                    and "404" in message)
            )
            if (_is_known_facebook_photo_failure and facebook_page_html):
                fetched_title = _facebook_page_title(facebook_page_html).lower()
                login_wall = (
                    "log in or sign up" in fetched_title
                    or "login" in fetched_title
                    or "login_form" in facebook_page_html.lower()
                    or "name=\"pass\"" in facebook_page_html.lower()
                )
                diagnostics["facebook_fallback_page_title"] = fetched_title[:160]
                diagnostics["facebook_fallback_blocked_by_login_wall"] = login_wall
                if login_wall:
                    # A login/interstitial page can contain unrelated CDN images
                    # (avatars, group covers, suggested content). Never present
                    # those as photos from the requested post.
                    diagnostics["facebook_fallback_error"] = (
                        "Facebook returned a login wall instead of the group post; "
                        "unrelated page images were intentionally rejected"
                    )
                    diagnostics.update(_facebook_page_structure_probe(facebook_page_html))
                else:
                    # A shared group post can embed the original public post as
                    # Relay JSON under attached_story. Extract only its Photo nodes,
                    # preferring viewer_image.uri; do not apply dimension thresholds.
                    attached_images, attached_stats = _facebook_attached_story_image_urls(
                        facebook_page_html
                    )
                    diagnostics.update(attached_stats)
                    if attached_images:
                        fallback_images = attached_images
                        filter_stats = {
                            "method": "attached_story_viewer_image_uri",
                            "matched": len(fallback_images),
                            "dimension_filter": False,
                            "scope": "attached_story_photo_nodes_only",
                        }
                        diagnostics["facebook_fallback_image_scope"] = "attached_story_photo_nodes"
                        diagnostics["facebook_image_filter"] = "none_attached_story_only"
                    else:
                        # Live Facebook Bloks pages omit the attached_story JSON key.
                        # In that layout the original public page story is still
                        # identifiable by its owner/story IDs and its four CDN
                        # renditions use the unique 120541 media namespace.
                        original_images, original_stats = _facebook_original_story_image_urls(
                            facebook_page_html
                        )
                        diagnostics.update(original_stats)
                        if original_images:
                            fallback_images = original_images
                            filter_stats = {
                                "method": "embedded_story_cdn_media_namespace",
                                "matched": len(fallback_images),
                                "dimension_filter": False,
                                "scope": "original_embedded_story_only",
                            }
                            diagnostics["facebook_fallback_image_scope"] = "original_embedded_story_only"
                            diagnostics["facebook_image_filter"] = "none_original_story_only"
                        else:
                            # Some group posts expose the original album as Relay
                            # Photo nodes outside attached_story and Bloks payloads.
                            album_images, album_stats = _facebook_album_photo_node_image_urls(
                                facebook_page_html
                            )
                            diagnostics.update(album_stats)
                            if album_images:
                                fallback_images = album_images
                                filter_stats = {
                                    "method": "relay_photo_node_cdn_uri",
                                    "matched": len(fallback_images),
                                    "dimension_filter": False,
                                    "scope": "relay_album_photo_nodes_only",
                                }
                                diagnostics["facebook_fallback_image_scope"] = "relay_album_photo_nodes"
                                diagnostics["facebook_image_filter"] = "none_relay_album_only"
                            else:
                                # Retain the existing fallback for other public Facebook layouts.
                                embedded_images, article_stats = _facebook_embedded_post_image_urls(
                                    facebook_page_html
                                )
                            diagnostics.update(article_stats)
                            fallback_images = embedded_images or _facebook_page_image_urls(
                                facebook_page_html
                            )
                            diagnostics["facebook_fallback_image_scope"] = (
                                "nested_embedded_post_article" if embedded_images
                                else "whole_public_post_html"
                            )
                            fallback_images, filter_stats = _facebook_large_image_urls(fallback_images)
                            diagnostics["facebook_image_filter"] = "facebook_content_image_rendition"
                    diagnostics["facebook_fallback_reason"] = (
                        "group_permalink_photo_fbid_missing_404"
                        if _is_group_permalink and "404" in message
                        else "gallery-dl_missing_fbid"
                    )
                    diagnostics["facebook_images_before_filter"] = len(fallback_images)
                    diagnostics["facebook_image_candidate_samples"] = fallback_images[:5]
                    diagnostics["facebook_images_after_filter"] = len(fallback_images)
                    diagnostics["facebook_image_dimension_filter"] = filter_stats
                    # Capture bounded page structure even when the preview is found:
                    # group-share albums may keep additional photos in Relay payloads.
                    diagnostics.update(_facebook_page_structure_probe(facebook_page_html))
                    if fallback_images:
                        diagnostics["extraction_method"] = "facebook_group_post_html_fallback"
                        diagnostics["facebook_album_photo_count"] = len(fallback_images)
                        return _result(urls=fallback_images, diagnostics=diagnostics)
                    diagnostics["facebook_fallback_error"] = (
                        "No qualifying Facebook post-photo CDN images found in fetched HTML"
                    )
                    diagnostics.update(_facebook_page_structure_probe(facebook_page_html))
            return _result(error=message, code=code, diagnostics=diagnostics)

        if pinterest_input:
            diagnostics["stdout_sample"] = [
                (line.strip()[:220] if not line.strip().startswith(("http://", "https://"))
                 else "{}://{}{}".format(urlsplit(line.strip()).scheme,
                                         urlsplit(line.strip()).netloc,
                                         urlsplit(line.strip()).path)[:220])
                for line in output_lines[:3]
            ]
            diagnostics["extracted_image_count"] = 0
            diagnostics["image_url_valid"] = False

        if is_tiktok:
            diagnostics["extraction_method"] = "tiktok_video_for_smart_frames"
            diagnostics["tiktok_video_url_count"] = len(found)
            return _result(videos=found, code=code, diagnostics=diagnostics)

        if "facebook.com" in url.lower() and len(found) > 1:
            diagnostics["facebook_images_before_filter"] = len(found)
            # Include a few extracted candidates in diagnostics so we can
            # identify Facebook rendition formats without downloading them.
            diagnostics["facebook_image_candidate_samples"] = found[:5]
            found, filter_stats = _facebook_large_image_urls(found)
            diagnostics["facebook_images_after_filter"] = len(found)
            diagnostics["facebook_image_filter"] = "all_large_renditions_by_url_dimensions"
            diagnostics["facebook_image_dimension_filter"] = filter_stats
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
                    fallback_images, filter_stats = _facebook_large_image_urls(fallback_images)
                    diagnostics["facebook_images_after_filter"] = len(fallback_images)
                    diagnostics["facebook_image_filter"] = "all_large_renditions_by_url_dimensions"
                    diagnostics["facebook_image_dimension_filter"] = filter_stats
                    return _result(urls=fallback_images, diagnostics=diagnostics)
                diagnostics["facebook_fallback_error"] = "No Facebook CDN image found in canonical post HTML"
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

    # Return the successful extraction result; without this, Python implicitly returns None.
    return _result(urls=found, code=code, diagnostics=diagnostics)