# Facebook group-post link probe

This isolated research tool checks what Facebook returns for a public share or
group-post URL. It tries the submitted URL, follows redirects, then tests
canonical group permalink/posts variants and a decoded `native_post` story URL
when that identifier is present.

It reports HTTP status, final URL, redirect chain, page title, likely login-wall
detection, Relay photo markers, and sample Facebook CDN image URLs. It can also
save the raw HTML responses for inspection.

## Run locally

Requires Python 3.9+ and no third-party packages:

```bash
python tools/facebook_group_probe.py "https://www.facebook.com/share/p/EXAMPLE/"
```

Save raw HTML alongside the JSON diagnostics:

```bash
python tools/facebook_group_probe.py "https://www.facebook.com/share/p/EXAMPLE/" --save-html probe-html
```

## Run from GitHub Actions

Open **Actions → Facebook Group Link Probe → Run workflow**, paste the public
Facebook URL, and start the run. Download the `facebook-group-probe-report`
artifact. It contains `facebook-probe-report.json` and the HTML responses.

## Important

- Anonymous HTTP only: no account login, cookies, browser profile, or private
  session is used.
- The probe does not bypass login walls or group privacy settings.
- A CDN URL count is not the same as a count of photos in the target post:
  page chrome and group-cover images can also appear. Use the saved HTML and
  Relay photo markers to distinguish the actual post media.
- This is a diagnostic probe, not the production extractor. It does not change
  the Android app or other platform extractors.
