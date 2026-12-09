package com.nezzer.galleryextractor;

import android.app.Activity;
import android.graphics.Color;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.net.Uri;
import org.json.JSONObject;

public final class FacebookLinkResolver {
    public interface Callback {
        void onResolved(String url, String error);
    }

    private FacebookLinkResolver() {}

    public static void resolve(Activity activity, String shareUrl, Callback callback) {
        Handler handler = new Handler(Looper.getMainLooper());
        FrameLayout root = activity.findViewById(android.R.id.content);
        WebView web = new WebView(activity);
        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(2, 2);
        params.leftMargin = -2;
        params.topMargin = -2;
        web.setLayoutParams(params);
        web.setAlpha(0.01f);
        web.setBackgroundColor(Color.TRANSPARENT);
        root.addView(web);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setJavaScriptCanOpenWindowsAutomatically(true);
        web.getSettings().setSupportMultipleWindows(false);
        web.getSettings().setLoadsImagesAutomatically(false);
        web.getSettings().setUserAgentString(
            "Mozilla/5.0 (Linux; Android 15; SM-G9910) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36");
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);

        final boolean[] finished = {false};
        final String[] lastPage = {shareUrl};
        final String[] lastTitle = {""};
        final Runnable[] timeout = new Runnable[1];
        final Runnable[] poll = new Runnable[1];

        Runnable cleanup = () -> {
            handler.removeCallbacks(poll[0]);
            try {
                web.stopLoading();
                root.removeView(web);
                web.destroy();
            } catch (Exception ignored) {}
        };

        java.util.function.BiConsumer<String, String> complete = (url, error) -> {
            if (finished[0]) return;
            finished[0] = true;
            handler.removeCallbacks(timeout[0]);
            cleanup.run();
            callback.onResolved(url, error);
        };

        timeout[0] = () -> complete.accept(null,
            "انتهت مهلة Facebook بعد 45 ثانية. آخر صفحة: " + lastPage[0] + " | العنوان: " + lastTitle[0]
            + ". لم يظهر رابط منشور نهائي؛ قد تكون هناك صفحة موافقة أو تحقق أو حظر داخل WebView.");
        handler.postDelayed(timeout[0], 45000);

        poll[0] = new Runnable() {
            @Override public void run() {
                if (finished[0]) return;
                String js = "(function(){var c=document.querySelector('link[rel=canonical]');"
                    + "var m=document.querySelector('meta[property=\\\"og:url\\\"]');"
                    + "return JSON.stringify({href:location.href,canonical:c?c.href:'',og:m?m.content:'',"
                    + "title:document.title,ready:document.readyState});})()";
                web.evaluateJavascript(js, value -> {
                    if (finished[0] || value == null || "null".equals(value)) return;
                    try {
                        String decoded = value;
                        if (decoded.startsWith("\\\"") && decoded.endsWith("\\\"")) {
                            decoded = new org.json.JSONTokener(decoded).nextValue().toString();
                        }
                        JSONObject data = new JSONObject(decoded);
                        lastPage[0] = data.optString("href", lastPage[0]);
                        lastTitle[0] = data.optString("title", "");
                        String[] candidates = {
                            data.optString("canonical"), data.optString("og"),
                            data.optString("href"), lastPage[0]
                        };
                        for (String candidate : candidates) {
                            if (candidate == null || candidate.isEmpty()) continue;
                            Uri uri = Uri.parse(candidate);
                            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase();
                            String path = uri.getPath() == null ? "" : uri.getPath().toLowerCase();
                            if ((host.equals("facebook.com") || host.endsWith(".facebook.com"))
                                    && !path.startsWith("/share/") && !path.equals("/")
                                    && !path.startsWith("/login") && !path.startsWith("/checkpoint")
                                    && !path.startsWith("/privacy/consent")) {
                                complete.accept(candidate, null);
                                return;
                            }
                        }
                    } catch (Exception ignored) {}
                    if (!finished[0]) handler.postDelayed(this, 1000);
                });
            }
        };

        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                lastPage[0] = url;
                if (!finished[0]) handler.removeCallbacks(poll[0]);
                if (!finished[0]) handler.post(poll[0]);
            }

            @Override public void onPageFinished(WebView view, String pageUrl) {
                lastPage[0] = pageUrl;
                if (!finished[0]) {
                    handler.removeCallbacks(poll[0]);
                    handler.post(poll[0]);
                }
            }

            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) lastPage[0] = view.getUrl() == null ? lastPage[0] : view.getUrl();
            }
        });
        web.loadUrl(shareUrl);
    }
}
