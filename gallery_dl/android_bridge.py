# Android bridge for the Nezzer Link Images prototype.
# The upstream gallery-dl package remains otherwise unchanged.
import contextlib
import io
import sys

def extract(url):
    url = (url or "").strip()
    if not url:
        return {"urls": [], "error": "Please enter a link."}
    stdout = io.StringIO()
    stderr = io.StringIO()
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
            message = stderr.getvalue().strip() or "No image URLs were returned. This link may need sign-in or may not be supported."
            return {"urls": [], "error": message, "code": int(code or 0)}
        return {"urls": found, "error": "", "code": int(code or 0)}
    except BaseException as exc:
        return {"urls": [], "error": "{}: {}".format(type(exc).__name__, exc)}
    finally:
        sys.argv = old_argv
