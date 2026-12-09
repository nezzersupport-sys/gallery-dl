# Android bridge for the Nezzer Link Images prototype.
# Return JSON text so Java never depends on Chaquopy collection conversions.
import contextlib
import io
import json
import sys


class _Capture(io.StringIO):
    """StringIO compatible with gallery-dl's CLI stream setup."""

    def reconfigure(self, **kwargs):
        # Android capture streams have no terminal encoding to reconfigure.
        # gallery-dl calls this on normal CLI stdout/stderr before writing.
        return None


def _result(urls=None, error="", code=0):
    return json.dumps({
        "urls": urls or [],
        "error": error or "",
        "code": int(code or 0),
    })


def extract(url):
    url = (url or "").strip()
    if not url:
        return _result(error="Please enter a link.")

    stdout = _Capture()
    stderr = _Capture()
    old_argv = sys.argv[:]
    try:
        sys.argv = ["gallery-dl", "--get-urls", "--no-colors", url]
        import gallery_dl
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = gallery_dl.main()

        found = []
        for line in stdout.getvalue().splitlines():
            value = line.strip()
            if value.startswith(("https://", "http://")) and value not in found:
                found.append(value)

        if not found:
            message = stderr.getvalue().strip() or (
                "No image URLs were returned. This link may need sign-in "
                "or may not be supported."
            )
            return _result(error=message, code=code)

        return _result(urls=found, code=code)
    except BaseException as exc:
        return _result(error="{}: {}".format(type(exc).__name__, exc))
    finally:
        sys.argv = old_argv
