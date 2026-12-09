# Android prototype

This branch adds an ARM64 Android application around the upstream gallery-dl Python package.

- Python runtime: Chaquopy 17.2 / Python 3.11
- Required Python dependency: Requests
- No remote extraction server is used.
- Minimum Android API: 24
- The app accepts shared text links, extracts direct URLs using gallery-dl, displays image previews, and sends a selected image to Nezzer using a content URI.

The first prototype deliberately uses a single ABI to reduce APK size. Some social networks may require authentication cookies or may change their page formats; those cases need additional testing.

The upstream gallery-dl project is licensed under GPL-2.0-only. See LICENSE.
