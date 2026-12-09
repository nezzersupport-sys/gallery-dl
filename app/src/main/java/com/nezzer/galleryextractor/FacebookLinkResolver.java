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
        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(1, 1);
        params.leftMargin = -2;
        params.topMargin = -2;
        web.setLayoutParams(params);
        web.setAlpha(0.01f);
        web.setBackgroundColor(Color.TRANSPARENT);
        root.addView(web);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setUserAgentString(
            "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36");
        CookieManager.getInstance().setAcceptCookie(true);

        final boolean[] finished = {false};
        final Runnable[] timeout = new Runnable[1];
        Runnable cleanup = () -> {
            try { root.removeView(web); web.stopLoading(); web.destroy(); } catch (Exception ignored) {}
        };
        java.util.function.BiConsumer<String, String> complete = (url, error) -> {
            if (finished[0]) return;
            finished[0] = true;
            handler.removeCallbacks(timeout[0]);
            cleanup.run();
            callback.onResolved(url, error);
        };

        timeout[0] = () -> complete.accept(null,
            "انتهت مهلة فتح Facebook دون الحصول على رابط المنشور. قد يتطلب الرابط موافقة أو تسجيل دخول.");
        handler.postDelayed(timeout[0], 30000);

        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView view, String pageUrl) {
                String js = "(function(){var c=document.querySelector('link[rel=canonical]');" +
                    "var m=document.querySelector('meta[property=\"og:url\"]');" +
                    "return JSON.stringify({href:location.href,canonical:c?c.href:'',og:m?m.content:''});})()";
                view.evaluateJavascript(js, value -> {
                    if (finished[0] || value == null || "null".equals(value)) return;
                    try {
                        String decoded = value;
                        if (decoded.startsWith("\"") && decoded.endsWith("\"")) {
                            decoded = new org.json.JSONTokener(decoded).nextValue().toString();
                        }
                        JSONObject data = new JSONObject(decoded);
                        String[] candidates = {data.optString("canonical"), data.optString("og"), data.optString("href"), pageUrl};
                        for (String candidate : candidates) {
                            if (candidate == null || candidate.isEmpty()) continue;
                            Uri uri = Uri.parse(candidate);
                            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase();
                            String path = uri.getPath() == null ? "" : uri.getPath().toLowerCase();
                            if ((host.equals("facebook.com") || host.endsWith(".facebook.com"))
                                    && !path.startsWith("/share/") && !path.equals("/")) {
                                complete.accept(candidate, null);
                                return;
                            }
                        }
                    } catch (Exception ignored) {}
                });
            }

            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    // Allow WebView redirects and page scripts to finish; timeout reports the final failure.
                }
            }
        });
        web.loadUrl(shareUrl);
    }
}
