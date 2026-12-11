package com.nezzer.galleryextractor;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.media.MediaMetadataRetriever;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.os.Handler;
import android.os.Looper;
import android.widget.Button;
import android.widget.EditText;
import android.widget.GridLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import androidx.core.content.FileProvider;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.Future;
import java.util.Collections;
import java.util.Comparator;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

public class MainActivity extends Activity {
    private volatile ExecutorService executor = Executors.newFixedThreadPool(4);
    private final List<Future<?>> activeTasks = Collections.synchronizedList(new ArrayList<>());
    private volatile long searchGeneration = 0;
    private WebView activeInstagramWebView;
    private Handler activeInstagramHandler;
    private WebView activeFacebookWebView;
    private Handler activeFacebookHandler;
    private final Set<HttpURLConnection> activeConnections =
        Collections.newSetFromMap(new ConcurrentHashMap<>());
    private volatile MediaMetadataRetriever activeVideoRetriever;

    private synchronized long beginNewSearch() {
        searchGeneration++;
        ExecutorService previousExecutor = executor;
        executor = Executors.newFixedThreadPool(4);
        synchronized (activeTasks) {
            for (Future<?> task : activeTasks) task.cancel(true);
            activeTasks.clear();
        }
        // Interrupt blocking network reads immediately; Future.cancel(true) alone
        // does not reliably unblock HttpURLConnection on Android.
        for (HttpURLConnection connection : activeConnections) {
            try { connection.disconnect(); } catch (Exception ignored) {}
        }
        activeConnections.clear();
        MediaMetadataRetriever oldRetriever = activeVideoRetriever;
        activeVideoRetriever = null;
        if (oldRetriever != null) {
            try { oldRetriever.release(); } catch (Exception ignored) {}
        }
        previousExecutor.shutdownNow();
        if (activeInstagramHandler != null) {
            activeInstagramHandler.removeCallbacksAndMessages(null);
            activeInstagramHandler = null;
        }
        if (activeInstagramWebView != null) {
            WebView old = activeInstagramWebView;
            activeInstagramWebView = null;
            try {
                old.stopLoading();
                if (old.getParent() instanceof ViewGroup) ((ViewGroup) old.getParent()).removeView(old);
                old.destroy();
            } catch (Exception ignored) {}
        }
        if (activeFacebookHandler != null) {
            activeFacebookHandler.removeCallbacksAndMessages(null);
            activeFacebookHandler = null;
        }
        if (activeFacebookWebView != null) {
            WebView old = activeFacebookWebView;
            activeFacebookWebView = null;
            try {
                old.stopLoading();
                if (old.getParent() instanceof ViewGroup) ((ViewGroup) old.getParent()).removeView(old);
                old.destroy();
            } catch (Exception ignored) {}
        }
        return searchGeneration;
    }

    private boolean isCurrentSearch(long generation) {
        return generation == searchGeneration;
    }

    private void requireCurrentSearch(long generation) throws InterruptedException {
        if (!isCurrentSearch(generation) || Thread.currentThread().isInterrupted()) {
            throw new InterruptedException("Superseded by a newer search");
        }
    }

    private void submitSearchTask(long generation, Runnable work) {
        Future<?> task = executor.submit(() -> {
            if (isCurrentSearch(generation) && !Thread.currentThread().isInterrupted()) work.run();
        });
        synchronized (activeTasks) {
            if (isCurrentSearch(generation)) activeTasks.add(task);
            else task.cancel(true);
        }
    }

    private static class FrameCandidate {
        final long timeMs;
        File file;
        Bitmap bitmap;
        final int[] signature;
        FrameCandidate(long timeMs, File file, int[] signature, Bitmap bitmap) {
            this.timeMs = timeMs;
            this.file = file;
            this.signature = signature;
            this.bitmap = bitmap;
        }
    }
    private EditText linkInput;
    private TextView status;
    private ProgressBar progress;
    private GridLayout grid;
    private Button copyReportButton;
    private Button searchAllButton;
    private final ArrayList<String> currentSearchImageUrls = new ArrayList<>();
    private final ArrayList<File> currentSearchLocalImages = new ArrayList<>();
    private String lastReport = "";

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
        buildScreen();
        acceptIncomingLink();
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private void buildScreen() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(18), dp(24), dp(18), dp(20));
        page.setBackgroundColor(Color.rgb(248, 249, 252));
        scroll.addView(page);

        TextView title = new TextView(this);
        title.setText("Nezzer Link Images");
        title.setTextSize(23);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        title.setTextColor(Color.rgb(28, 38, 58));
        page.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("استخرج الصور من رابط صفحة أو منشور، ثم ابحث بها مباشرة.");
        subtitle.setTextSize(14);
        subtitle.setTextColor(Color.DKGRAY);
        subtitle.setPadding(0, dp(7), 0, dp(16));
        page.addView(subtitle);

        linkInput = new EditText(this);
        linkInput.setSingleLine(true);
        linkInput.setTextSize(14);
        linkInput.setHint("https://example.com/post");
        page.addView(linkInput, new LinearLayout.LayoutParams(-1, dp(54)));

        Button extract = new Button(this);
        extract.setText("استخراج الصور");
        page.addView(extract, new LinearLayout.LayoutParams(-1, dp(52)));
        extract.setOnClickListener(v -> extractImages());

        progress = new ProgressBar(this);
        progress.setVisibility(View.GONE);
        page.addView(progress, new LinearLayout.LayoutParams(-1, dp(5)));

        status = new TextView(this);
        status.setText("ألصق رابطاً للبدء.");
        status.setTextSize(13);
        status.setTextColor(Color.DKGRAY);
        status.setPadding(0, dp(12), 0, dp(12));
        status.setTextIsSelectable(true);
        page.addView(status);

        copyReportButton = new Button(this);
        copyReportButton.setText("نسخ تقرير الخطأ");
        copyReportButton.setVisibility(View.GONE);
        copyReportButton.setOnClickListener(v -> {
            if (lastReport.isEmpty()) return;
            try {
                android.content.ClipboardManager clipboard =
                    (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                if (clipboard == null) throw new IllegalStateException("Clipboard service unavailable");
                String safeReport = lastReport.length() > 40000
                    ? lastReport.substring(0, 40000) + "\\n[report truncated]" : lastReport;
                clipboard.setPrimaryClip(android.content.ClipData.newPlainText("Nezzer extraction report", safeReport));
                status.setText("تم نسخ تقرير التشخيص. أرسله هنا.");
            } catch (Exception e) {
                status.setText("تعذر نسخ التقرير: " + e.getClass().getSimpleName());
            }
        });
        page.addView(copyReportButton, new LinearLayout.LayoutParams(-1, dp(48)));

        searchAllButton = new Button(this);
        searchAllButton.setText("البحث بكل الصور في Google Lens");
        searchAllButton.setVisibility(View.GONE);
        searchAllButton.setOnClickListener(v -> launchAllImagesInLens());
        page.addView(searchAllButton, new LinearLayout.LayoutParams(-1, dp(50)));

        grid = new GridLayout(this);
        grid.setColumnCount(3);
        grid.setUseDefaultMargins(true);
        page.addView(grid, new LinearLayout.LayoutParams(-1, -2));
        setContentView(scroll);
    }

    private void acceptIncomingLink() {
        acceptIncomingLink(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        acceptIncomingLink(intent);
    }

    private void acceptIncomingLink(Intent intent) {
        if (intent == null || linkInput == null) return;
        String incoming = null;
        String action = intent.getAction();

        if (Intent.ACTION_SEND.equals(action)) {
            incoming = intent.getStringExtra(Intent.EXTRA_TEXT);
            if (incoming == null || incoming.trim().isEmpty()) {
                incoming = intent.getStringExtra(Intent.EXTRA_SUBJECT);
            }
            if (incoming == null || incoming.trim().isEmpty()) {
                CharSequence html = intent.getCharSequenceExtra(Intent.EXTRA_HTML_TEXT);
                if (html != null) incoming = html.toString();
            }
        }

        if ((incoming == null || incoming.trim().isEmpty()) && intent.getClipData() != null) {
            android.content.ClipData clip = intent.getClipData();
            for (int i = 0; i < clip.getItemCount(); i++) {
                CharSequence text = clip.getItemAt(i).getText();
                if (text != null && text.toString().trim().startsWith("http")) {
                    incoming = text.toString();
                    break;
                }
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null && ("http".equalsIgnoreCase(uri.getScheme())
                        || "https".equalsIgnoreCase(uri.getScheme()))) {
                    incoming = uri.toString();
                    break;
                }
            }
        }

        if ((incoming == null || incoming.trim().isEmpty()) && intent.getData() != null) {
            incoming = intent.getData().toString();
        }

        String link = extractFirstHttpUrl(incoming);
        if (link != null) {
            linkInput.setText(link);
            linkInput.setSelection(linkInput.length());
            extractImages();
        }
    }

    private String extractFirstHttpUrl(String sharedText) {
        if (sharedText == null) return null;
        java.util.regex.Matcher matcher = java.util.regex.Pattern
            .compile("https?://[^\\s<>\\\"']+", java.util.regex.Pattern.CASE_INSENSITIVE)
            .matcher(sharedText.trim());
        if (!matcher.find()) return null;
        String url = matcher.group();
        while (!url.isEmpty() && ".,;:!?)]}\\\"'".indexOf(url.charAt(url.length() - 1)) >= 0) {
            url = url.substring(0, url.length() - 1);
        }
        return url.isEmpty() ? null : url;
    }

    private void extractImages() {
        String link = linkInput.getText().toString().trim();
        if (link.isEmpty()) { linkInput.setError("أدخل الرابط أولاً"); return; }
        final long generation = beginNewSearch();
        lastReport = "";
        copyReportButton.setVisibility(View.GONE);
        grid.removeAllViews();
        currentSearchImageUrls.clear();
        currentSearchLocalImages.clear();
        searchAllButton.setVisibility(View.GONE);
        searchAllButton.setEnabled(true);
        progress.setVisibility(View.VISIBLE);

        // Instagram photo posts must bypass gallery-dl/direct HTTP extraction.
        // Instagram commonly rejects that route for photos; use the internal
        // WebView collector immediately. Reel/video URLs do not match /p/.
        if (isInstagramPhotoPost(link)) {
            status.setText("جارٍ فتح منشور Instagram في المتصفح الداخلي واستخراج الصور...");
            JSONObject initialReport = new JSONObject();
            try {
                initialReport.put("input", link);
                initialReport.put("strategy", "instagram_photo_webview_first");
                initialReport.put("direct_extraction", "skipped");
            } catch (Exception ignored) {}
            extractInstagramPhotosWithWebView(link, initialReport.toString(), generation);
            return;
        }

        // Public Facebook share/group posts are rendered in a hidden WebView first.
        // This mirrors the previously successful browser-DOM extraction, without
        // showing a browser UI or asking the user to sign in.
        if (isFacebookGroupPostLink(link)) {
            status.setText("جارٍ استخراج صور منشور Facebook...");
            extractFacebookGroupPostHiddenWebView(link, generation);
            return;
        }

        // Keep the normal direct resolver for videos and every other platform.
        extractResolvedImages(link, generation);
    }

    private void extractResolvedImages(String link, long generation) {
        status.setText("جارٍ تحليل الرابط واستخراج الصور...");
        submitSearchTask(generation, () -> {
            try {
                requireCurrentSearch(generation);
                File searchFolder = new File(getCacheDir(), "search-" + generation);
                File mediaFolder = new File(searchFolder, "media");
                if (!mediaFolder.exists() && !mediaFolder.mkdirs()) throw new IllegalStateException("تعذر إنشاء مجلد البحث المؤقت.");
                PyObject bridge = Python.getInstance().getModule("gallery_dl.android_bridge");
                PyObject result = bridge.callAttr("extract", link, mediaFolder.getAbsolutePath());
                requireCurrentSearch(generation);
                if (result == null) {
                    throw new IllegalStateException(
                        "Python bridge returned null from extract(); no JSON result was received."
                    );
                }
                String resultJson = result.toString();
                if (resultJson == null || resultJson.trim().isEmpty() || "None".equals(resultJson)) {
                    throw new IllegalStateException(
                        "Python bridge returned an empty result instead of JSON."
                    );
                }
                JSONObject payload = new JSONObject(resultJson);
                JSONArray imageUrls = payload.optJSONArray("urls");
                List<String> urls = new ArrayList<>();
                if (imageUrls != null) {
                    for (int i = 0; i < imageUrls.length(); i++) {
                        String value = imageUrls.optString(i, "");
                        if (!value.isEmpty()) urls.add(value);
                    }
                }
                String downloadedVideoPath = payload.optString("video_file", "");
                JSONArray videoArray = payload.optJSONArray("videos");
                JSONObject parsedVideoHeaders = payload.optJSONObject("video_headers");
                final JSONObject videoHeaders = parsedVideoHeaders != null
                    ? parsedVideoHeaders : new JSONObject();
                List<String> videoUrls = new ArrayList<>();
                if (videoArray != null) {
                    for (int i = 0; i < videoArray.length(); i++) {
                        String value = videoArray.optString(i, "");
                        if (!value.isEmpty()) videoUrls.add(value);
                    }
                }
                String error = payload.optString("error", "");
                JSONObject diagnostics = payload.optJSONObject("diagnostics");
                JSONObject report = new JSONObject();
                try {
                    report.put("input", link);
                    report.put("error", error);
                    report.put("diagnostics", diagnostics != null ? diagnostics : new JSONObject());
                } catch (Exception ignored) {}
                String reportText = report.toString(2);
                runOnUiThread(() -> {
                    if (!isCurrentSearch(generation)) return;
                    progress.setVisibility(View.GONE);
                    String normalizedInput = link.toLowerCase(java.util.Locale.ROOT);
                    boolean isPinterestLink = normalizedInput.contains("pinterest.")
                        || normalizedInput.contains("pin.it");
                    if (isPinterestLink && !videoUrls.isEmpty()) {
                        lastReport = reportText;
                        copyReportButton.setText("نسخ تقرير التشخيص");
                        copyReportButton.setVisibility(View.VISIBLE);
                        status.setText("تم العثور على فيديو Pinterest. جارٍ استخراج اللقطات الذكية...");
                        processTikTokVideo(videoUrls, videoHeaders, downloadedVideoPath, urls, generation);
                        return;
                    }
                    if (!downloadedVideoPath.isEmpty()) {
                        lastReport = reportText;
                        copyReportButton.setText("نسخ تقرير التشخيص");
                        copyReportButton.setVisibility(View.VISIBLE);
                        status.setText("تم تنزيل الفيديو عبر yt-dlp. جارٍ استخراج اللقطات الذكية...");
                        processTikTokVideo(videoUrls, videoHeaders, downloadedVideoPath, urls, generation);
                        return;                    }
                    if (urls.isEmpty() && !videoUrls.isEmpty()) {
                        lastReport = reportText;
                        copyReportButton.setText("نسخ تقرير التشخيص");
                        copyReportButton.setVisibility(View.VISIBLE);
                        status.setText("تم العثور على فيديو. جارٍ استخراج اللقطات الذكية منه...");
                        processTikTokVideo(videoUrls, videoHeaders, "", new ArrayList<>(), generation);
                        return;
                    }
                    if (urls.isEmpty() && isInstagramPhotoPost(link)) {
                        status.setText("تعذر الاستخراج المباشر. جارٍ فتح المنشور داخل متصفح داخلي لاستخراج الصور...");
                        extractInstagramPhotosWithWebView(link, reportText, generation);
                        return;
                    }
                    if (urls.isEmpty()) {
                        lastReport = reportText;
                        copyReportButton.setVisibility(View.VISIBLE);
                        status.setText("لم يتم العثور على صور.\\n" + error + "\\n\\nتقرير التشخيص:\\n" + reportText);
                        return;
                    }
                    lastReport = reportText;
                    copyReportButton.setText("نسخ تقرير التشخيص");
                    copyReportButton.setVisibility(View.VISIBLE);
                    status.setText("تم العثور على " + urls.size() + " صورة. اضغط زر البحث لإرسال الصور إلى Google Lens، أو اختر صورة لمعاينتها.");
                    showImages(urls);
                });
            } catch (Exception e) {
                if (!isCurrentSearch(generation)) return;
                runOnUiThread(() -> {
                    if (!isCurrentSearch(generation)) return;
                    progress.setVisibility(View.GONE);
                    lastReport = "Exception: " + e.getClass().getName() + "\\nMessage: " + e.getMessage();
                    copyReportButton.setVisibility(View.VISIBLE);
                    status.setText("حدث خطأ أثناء الاستخراج: " + e.getMessage() + "\\n\\n" + lastReport);
                });
            }
        });
    }

    private boolean isFacebookGroupPostLink(String value) {
        try {            Uri uri = Uri.parse(value);
            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(java.util.Locale.US);
            String path = uri.getPath() == null ? "" : uri.getPath().toLowerCase(java.util.Locale.US);
            boolean facebook = host.equals("facebook.com") || host.endsWith(".facebook.com");
            return facebook && (path.startsWith("/share/p/")
                || path.matches("/groups/\\d+/(?:permalink|posts)/\\d+/?"));
        } catch (Exception ignored) {
            return false;
        }
    }

    // Replays the successful browser experiment using DOM images after Facebook
    // finishes rendering. The WebView is invisible and has no login/session setup.
    private void extractFacebookGroupPostHiddenWebView(String link, long generation) {
        if (!isCurrentSearch(generation)) return;
        final WebView webView = new WebView(this);
        activeFacebookWebView = webView;
        final boolean[] completed = { false };
        final Handler handler = new Handler(Looper.getMainLooper());
        activeFacebookHandler = handler;
        // Keep the browser completely invisible, but give it a real viewport.
        // A 1x1 WebView can trigger tiny-viewport layouts and prevent lazy content
        // (including the attached post photos) from being rendered by Facebook.
        webView.setVisibility(View.INVISIBLE);
        webView.setAlpha(0f);
        ViewGroup decor = (ViewGroup) getWindow().getDecorView();
        decor.addView(webView, new ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT
        ));

        final List<String> collected = new ArrayList<>();
        final int[] pass = { 0 };
        final String[] pageTitle = { "" };
        final String[] finalPageUrl = { link };
        final int[] sourceLength = { 0 };
        final String[] completeSourceSnapshot = { "" };
        final String[] sourceArtifactPath = { "" };
        final int[] sourcePhotoTypeCount = { 0 };
        final int[] rawIsMediaCount = { 0 }, rawPhotoSetCount = { 0 }, rawOriginalIdCount = { 0 }, rawTypenameCount = { 0 }, rawViewerCount = { 0 };
        final int[] srcIsMediaCount = { 0 }, srcPhotoSetCount = { 0 }, srcOriginalIdCount = { 0 }, srcTypenameCount = { 0 }, srcViewerCount = { 0 };
        final String[] extraSourceDiagnostics = { "{}" };
        final int[] sourceOwnerMatchCount = { 0 };
        final int[] sourceViewerCount = { 0 };
        final int[] sourceImageCount = { 0 };
        final String[] originalContentId = { "" };
        final String[] originalContentOwnerId = { "" };
        final String[] loadError = { "" };
        final int[] fallbackIndex = { 0 };
        final List<String> fallbackUrls = new ArrayList<>();
        // Keep the original share-link fallbacks, but also retry the resolved
        // canonical post URL when Facebook attempts to hand off to fb://native_post.
        fallbackUrls.add(link.replace("www.facebook.com", "m.facebook.com"));
        fallbackUrls.add(link.replace("www.facebook.com", "touch.facebook.com"));
        fallbackUrls.add(link.replace("www.facebook.com", "mbasic.facebook.com"));
        final Runnable[] collectPass = new Runnable[1];

        Runnable cleanup = () -> {
            handler.removeCallbacksAndMessages(null);
            webView.stopLoading();
            if (webView.getParent() instanceof ViewGroup) {
                ((ViewGroup) webView.getParent()).removeView(webView);
            }
            webView.destroy();
            if (activeFacebookWebView == webView) activeFacebookWebView = null;
            if (activeFacebookHandler == handler) activeFacebookHandler = null;
        };

        // Repeatedly inspect HTML, rendered post DOM and captured fetch/XHR payloads.
        // The browser remains hidden; no login or private session is requested.
        String javascript = "(function(){"
            + "var html=document.documentElement?document.documentElement.outerHTML:'';"
            + "var source=html.replace(/&amp;/g,'&').replace(/&#38;/g,'&').split(String.fromCharCode(92)+'/').join('/').split(String.fromCharCode(92)+'\\\\\"').join('\"');"
            + "function occurrences(s,t){var n=0,p=0;while((p=s.indexOf(t,p))>=0){n++;p+=t.length;}return n;}"
            + "var rawIsMedia=occurrences(html,'__isMedia'),rawPhotoSet=occurrences(html,'PhotoSetAttachment'),rawOriginalId=occurrences(html,'original_content_id'),rawTypename=occurrences(html,'__typename'),rawViewer=occurrences(html,'viewer_image');"
            + "var srcIsMedia=occurrences(source,'__isMedia'),srcPhotoSet=occurrences(source,'PhotoSetAttachment'),srcOriginalId=occurrences(source,'original_content_id'),srcTypename=occurrences(source,'__typename'),srcViewer=occurrences(source,'viewer_image');"
            + "var broad={attachedStory:occurrences(html,'attached_story'),story:occurrences(html,'story'),photo:occurrences(html,'Photo'),viewer:occurrences(html,'viewer'),graphql:occurrences(html,'graphql'),bbox:occurrences(html,'__bbox'),require:occurrences(html,'require'),script:occurrences(html,'<script'),json:occurrences(html,'application/json')};"
            + "var scripts=document.scripts||[],inlineScriptChars=0,scriptSrc=[];for(var si=0;si<scripts.length;si++){inlineScriptChars+=(scripts[si].textContent||'').length;if(scripts[si].src&&scriptSrc.length<12)scriptSrc.push(scripts[si].src);}"
            + "var resources=[],entries=(performance.getEntriesByType&&performance.getEntriesByType('resource'))||[];for(var ri=0;ri<entries.length&&resources.length<18;ri++){var ru=entries[ri].name||'';if(/graphql|photo|story|permalink|api|ajax|require/i.test(ru))resources.push(ru.slice(0,300));}"
            + "var photoSet=/PhotoSetAttachment/.test(source)&&/original_content_id/.test(source);"
            + "var originalId=(source.match(/original_content_id.{0,40}?(\\d{8,})/)||[])[1]||'';"
            + "var ownerId=(source.match(/original_content_owner_id.{0,40}?(\\d{5,})/)||[])[1]||'';"
            + "var best={},domBest={},at=0,photoNodes=0,photoTypeCount=0,ownerMatchCount=0,viewerCount=0,imageCount=0;"
            + "function add(raw){try{var u=String(raw||'').trim().replace(/&amp;/g,'&').replace(/&#38;/g,'&').replace(/\\\\\\//g,'/');"
            + "u=u.split(/%22|[\\\"'{}<>\\\\s]/i)[0].replace(/[),;]+$/,'');if(!/^https?:\\/\\//i.test(u))return;"
            + "var x=new URL(u),h=x.hostname.toLowerCase(),p=x.pathname;"
            + "if(x.search.indexOf('%22')>=0||x.search.indexOf('canonicalUrl')>=0)return;"
            + "if(!h.endsWith('fbcdn.net')||!/\\/v\\/t39\\.30808-6\\//.test(p))return;"
            + "var m=p.match(/_(\\d{13,})_\\d+_n\\./);if(!m)return;"
            + "var id=m[1],dim=(x.search.match(/[?&]cstp=mx(\\d+)x(\\d+)/)||[]),score=dim.length?Number(dim[1])*Number(dim[2]):0;"
            + "if(!best[id]||score>best[id].score)best[id]={url:x.href,score:score};"
            + "}catch(e){}}"
            + "if(photoSet&&ownerId){var token='\\\"__typename\\\":\\\"Photo\\\"';"
            + "while((at=source.indexOf(token,at))>=0){photoTypeCount++;"
            + "var next=source.indexOf(token,at+token.length);"
            + "var end=next>at&&next-at<12000?next:Math.min(source.length,at+12000);"
            + "var segment=source.slice(at,end);"
            + "var ownerRe=new RegExp('\\\"owner\\\"\\\\s*:\\\\s*\\\\{[^}]{0,500}\\\"id\\\"\\\\s*:\\\\s*\\\"'+ownerId+'\\\"');"
            + "if(ownerRe.test(segment)){ownerMatchCount++;"
            + "var viewer=segment.match(/\\\"viewer_image\\\"\\s*:\\s*\\{[^}]{0,500}?\\\"uri\\\"\\s*:\\s*\\\"([^\\\"]+)\\\"/);"
            + "var image=segment.match(/\\\"image\\\"\\s*:\\s*\\{[^}]{0,500}?\\\"uri\\\"\\s*:\\s*\\\"([^\\\"]+)\\\"/);"
            + "if(viewer){viewerCount++;add(viewer[1]);}else if(image){imageCount++;add(image[1]);}"
            + "photoNodes++;}at+=token.length;}}"
            + "var out=Object.keys(best).map(function(k){return best[k].url;}),domOut=[];"
            + "try{var roots=[].slice.call(document.querySelectorAll('[role=\"article\"],article'));var root=null,rootScore=-1;"
            + "for(var ri2=0;ri2<roots.length;ri2++){var candidateRoot=roots[ri2],candidateHtml=candidateRoot.innerHTML||'',candidateImgs=[].slice.call(candidateRoot.querySelectorAll('img')),score=0;"
            + "for(var ci=0;ci<candidateImgs.length;ci++){var cw=candidateImgs[ci].naturalWidth||candidateImgs[ci].width||0,ch=candidateImgs[ci].naturalHeight||candidateImgs[ci].height||0,ca=(candidateImgs[ci].alt||'').toLowerCase();if(cw>=180&&ch>=180&&!/profile|cover|group photo/.test(ca))score+=1;}"
            + "if(originalId&&candidateHtml.indexOf(originalId)>=0)score+=1000;if(score>rootScore&&score>0){root=candidateRoot;rootScore=score;}}"
            + "var scope=root||document,imgs=[].slice.call(scope.querySelectorAll('img'));"
            + "for(var di=0;di<imgs.length;di++){var im=imgs[di],iw=im.naturalWidth||im.width||0,ih=im.naturalHeight||im.height||0;if(iw<180||ih<180)continue;"
            + "var alt=(im.alt||'').toLowerCase(),marker=((im.getAttribute('data-visualcompletion')||'')+' '+(im.getAttribute('data-imgperflogname')||'')).toLowerCase();if(/profile|cover|group photo/.test(alt+' '+marker))continue;"
            + "var raw=im.currentSrc||im.src||'';if(!raw)continue;try{var du=new URL(raw,location.href);if(!/(^|\\.)fbcdn\\.net$/i.test(du.hostname))continue;if(!/^https?:$/.test(du.protocol))continue;var key=du.pathname;if(!domBest[key]||iw*ih>domBest[key].score)domBest[key]={url:du.href,score:iw*ih};}catch(e){}}"
            + "domOut=Object.keys(domBest).map(function(k){return domBest[k].url;});}catch(e){}"
            + "try{var logs=window.__nezzerNetworkLog||[];for(var ni=0;ni<logs.length;ni++){var body=String(logs[ni].body||'');"
            + "var re=/https?:((?:(?!https?:)(?!%22)[^'\"\\s<>])*)fbcdn\\.net((?:(?!https?:)(?!%22)[^'\"\\s<>])*)/gi,match;"
            + "while((match=re.exec(body))!==null){var candidate=match[0].replace(/\\\\\\//g,'/').replace(/\\\\u0026/g,'&').replace(/&amp;/g,'&');add(candidate);}}}catch(e){}"
            + "out=Object.keys(best).map(function(k){return best[k].url;});"
            + "var inlineScripts=[];for(var si2=0;si2<scripts.length;si2++){var st=scripts[si2].textContent||'';if(st&&inlineScripts.length<120)inlineScripts.push(st.slice(0,250000));}"
            + "var net=window.__nezzerNetworkLog||[];"
            + "return JSON.stringify({sourcePhotoUrls:out,domPhotoUrls:domOut,photoSet:photoSet,originalContentId:originalId,"
            + "originalContentOwnerId:ownerId,photoNodeCount:photoNodes,photoTypeCount:photoTypeCount,"
            + "ownerMatchCount:ownerMatchCount,viewerImageCount:viewerCount,imageUriCount:imageCount,"
            + "rawIsMedia:rawIsMedia,rawPhotoSet:rawPhotoSet,rawOriginalId:rawOriginalId,rawTypename:rawTypename,rawViewer:rawViewer,"
            + "srcIsMedia:srcIsMedia,srcPhotoSet:srcPhotoSet,srcOriginalId:srcOriginalId,srcTypename:srcTypename,srcViewer:srcViewer,"
            + "broad:broad,scriptCount:scripts.length,inlineScriptChars:inlineScriptChars,scriptSources:scriptSrc,resourceHints:resources,"
            + "sourceLength:html.length,title:document.title,url:location.href,fullHtml:html,inlineScripts:inlineScripts,networkLog:net,pipeTrace:window.__nezzerPipeTrace||[]});})()";

        collectPass[0] = () -> {
            if (completed[0] || !isCurrentSearch(generation)) return;
            // Trigger lazy-loaded post media like the Playwright probe: scroll
            // the hidden browser in small steps while repeated DOM/network scans run.
            if (pass[0] % 3 == 0) {
                webView.evaluateJavascript(
                    "(function(){var h=Math.max(document.body?document.body.scrollHeight:0,document.documentElement?document.documentElement.scrollHeight:0);window.scrollTo(0,Math.min(h,window.scrollY+Math.max(500,window.innerHeight*0.85)));return h;})()",
                    null
                );
            }
            webView.evaluateJavascript(javascript, value -> {
                if (completed[0] || !isCurrentSearch(generation)) return;
                try {
                    Object decoded = new org.json.JSONTokener(value).nextValue();
                    JSONObject result = decoded instanceof String
                        ? new JSONObject((String) decoded) : (JSONObject) decoded;
                    JSONArray sourceUrls = result.optJSONArray("sourcePhotoUrls");
                    if (result.optBoolean("photoSet", false) && sourceUrls != null && sourceUrls.length() > 0) {
                        collected.clear();
                        for (int i = 0; i < sourceUrls.length(); i++) {
                            String candidate = sourceUrls.optString(i, "");
                            if (!candidate.isEmpty() && !collected.contains(candidate)) collected.add(candidate);
                        }
                        pass[0] = 13;
                    }
                    {
                        JSONArray domUrls = result.optJSONArray("domPhotoUrls");
                        if (domUrls != null) {
                            for (int i = 0; i < domUrls.length(); i++) {
                                String candidate = domUrls.optString(i, "");
                                if (!candidate.isEmpty() && !collected.contains(candidate)) collected.add(candidate);
                            }
                        }
                        if (!collected.isEmpty() && pass[0] >= 11) pass[0] = 29;
                    }
                    sourceLength[0] = result.optInt("sourceLength", sourceLength[0]);
                    try { JSONObject snapshot = new JSONObject(); snapshot.put("url", result.optString("url", "")); snapshot.put("title", result.optString("title", "")); snapshot.put("html", result.optString("fullHtml", "")); snapshot.put("inline_scripts", result.optJSONArray("inlineScripts") != null ? result.optJSONArray("inlineScripts") : new JSONArray()); snapshot.put("network_log", result.optJSONArray("networkLog") != null ? result.optJSONArray("networkLog") : new JSONArray()); snapshot.put("weblite_pipe_trace", result.optJSONArray("pipeTrace") != null ? result.optJSONArray("pipeTrace") : new JSONArray()); completeSourceSnapshot[0] = snapshot.toString(); } catch (Exception ignored) {}
                    sourcePhotoTypeCount[0] = result.optInt("photoTypeCount", sourcePhotoTypeCount[0]);
                    rawIsMediaCount[0] = result.optInt("rawIsMedia", rawIsMediaCount[0]);
                    rawPhotoSetCount[0] = result.optInt("rawPhotoSet", rawPhotoSetCount[0]);
                    rawOriginalIdCount[0] = result.optInt("rawOriginalId", rawOriginalIdCount[0]);
                    rawTypenameCount[0] = result.optInt("rawTypename", rawTypenameCount[0]);
                    rawViewerCount[0] = result.optInt("rawViewer", rawViewerCount[0]);
                    srcIsMediaCount[0] = result.optInt("srcIsMedia", srcIsMediaCount[0]);
                    srcPhotoSetCount[0] = result.optInt("srcPhotoSet", srcPhotoSetCount[0]);
                    srcOriginalIdCount[0] = result.optInt("srcOriginalId", srcOriginalIdCount[0]);
                    srcTypenameCount[0] = result.optInt("srcTypename", srcTypenameCount[0]);
                    srcViewerCount[0] = result.optInt("srcViewer", srcViewerCount[0]);
                    JSONObject extra = result.optJSONObject("broad");
                    if (extra != null) extraSourceDiagnostics[0] = new JSONObject(result.toString()).toString();
                    sourceOwnerMatchCount[0] = result.optInt("ownerMatchCount", sourceOwnerMatchCount[0]);
                    sourceViewerCount[0] = result.optInt("viewerImageCount", sourceViewerCount[0]);
                    sourceImageCount[0] = result.optInt("imageUriCount", sourceImageCount[0]);
                    originalContentId[0] = result.optString("originalContentId", originalContentId[0]);
                    originalContentOwnerId[0] = result.optString("originalContentOwnerId", originalContentOwnerId[0]);
                    pageTitle[0] = result.optString("title", pageTitle[0]);
                    finalPageUrl[0] = result.optString("url", finalPageUrl[0]);
                } catch (Exception ignored) {}
                pass[0]++;
                if (pass[0] < 30) {
                    handler.postDelayed(collectPass[0], 850);
                    return;
                }
                completed[0] = true;
                cleanup.run();
                if (!isCurrentSearch(generation)) return;
                if (!completeSourceSnapshot[0].isEmpty()) {
                    try {
                        File sourceDir = new File(getCacheDir(), "facebook-source");
                        if (!sourceDir.exists()) sourceDir.mkdirs();
                        File sourceFile = new File(sourceDir, "facebook-source-" + generation + ".json");
                        try (FileOutputStream output = new FileOutputStream(sourceFile)) { output.write(completeSourceSnapshot[0].getBytes(java.nio.charset.StandardCharsets.UTF_8)); }
                        sourceArtifactPath[0] = sourceFile.getAbsolutePath();
                    } catch (Exception ignored) {}
                }
                progress.setVisibility(View.GONE);
                JSONObject report = new JSONObject();
                try {
                    report.put("input", link);
                    report.put("strategy", "facebook_source_first_dom_post_image_fallback");
                    report.put("login_requested", false);
                    report.put("webview_visible", false);
                    report.put("browser_passes", pass[0]);
                    report.put("browser_image_count", collected.size());
                    report.put("source_photo_count", collected.size());
                    report.put("source_attachment_type", "PhotoSetAttachment");
                    report.put("source_analysis_only", false);
                    report.put("dom_fallback_enabled", true);
                    report.put("source_code_length", sourceLength[0]);
                    report.put("complete_source_artifact", sourceArtifactPath[0]);
                    report.put("complete_source_json_length", completeSourceSnapshot[0].length());
                    report.put("source_photo_type_count", sourcePhotoTypeCount[0]);
                    report.put("raw_is_media_count", rawIsMediaCount[0]);
                    report.put("raw_photo_set_count", rawPhotoSetCount[0]);
                    report.put("raw_original_content_id_count", rawOriginalIdCount[0]);
                    report.put("raw_typename_count", rawTypenameCount[0]);
                    report.put("raw_viewer_image_count", rawViewerCount[0]);
                    report.put("source_is_media_count", srcIsMediaCount[0]);
                    report.put("source_photo_set_count", srcPhotoSetCount[0]);
                    report.put("source_original_content_id_count", srcOriginalIdCount[0]);
                    report.put("source_typename_count", srcTypenameCount[0]);
                    report.put("source_viewer_image_count_raw", srcViewerCount[0]);
                    try {
                        JSONObject probe = new JSONObject(extraSourceDiagnostics[0]);
                        JSONObject compactProbe = new JSONObject();
                        String[] keys = {"url","title","photoSet","originalContentId","originalContentOwnerId","photoNodeCount","photoTypeCount","ownerMatchCount","viewerImageCount","imageUriCount","scriptCount","sourceLength"};
                        for (String key : keys) if (probe.has(key)) compactProbe.put(key, probe.opt(key));
                        compactProbe.put("domPhotoCount", collected.size());
                        report.put("source_probe", compactProbe);
                    } catch (Exception ignored) { report.put("source_probe", new JSONObject()); }
                    report.put("source_owner_match_count", sourceOwnerMatchCount[0]);
                    report.put("source_viewer_image_count", sourceViewerCount[0]);
                    report.put("source_image_uri_count", sourceImageCount[0]);
                    report.put("original_content_id", originalContentId[0]);
                    report.put("original_content_owner_id", originalContentOwnerId[0]);
                    report.put("page_title", pageTitle[0]);
                    report.put("final_url", finalPageUrl[0]);
                    report.put("webview_load_error", loadError[0]);
                    report.put("fallback_hosts_tried", fallbackIndex[0]);
                } catch (Exception ignored) {}
                lastReport = report.toString();
                copyReportButton.setText("نسخ تقرير التشخيص");
                copyReportButton.setVisibility(View.VISIBLE);
                if (!collected.isEmpty()) {
                    status.setText("تم العثور على " + collected.size()
                        + " صورة من منشور Facebook. اضغط على الصورة لإرسالها إلى Nezzer.");
                    showImages(collected);
                } else {
                    status.setText("لم تظهر صور المنشور في العرض العام. انسخ تقرير التشخيص.");
                }
            });
        };

        webView.setWebViewClient(new WebViewClient() {
            // Facebook may redirect a public share URL to its native-app deep link.
            // Never hand fb:// (or any non-web scheme) to Android from this hidden
            // browser; cancel that navigation and retain the current web document.
            private boolean isWebUrl(String url) {
                return url != null && (url.regionMatches(true, 0, "https://", 0, 8)
                    || url.regionMatches(true, 0, "http://", 0, 7));
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, String url) {
                if (!isWebUrl(url)) {
                    loadError[0] = "Blocked non-web navigation: " + url;
                    if (url != null && url.regionMatches(true, 0, "fb://", 0, 5)) {
                        tryFallback(view);
                    }
                    return true;
                }
                return false;
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, android.webkit.WebResourceRequest request) {
                String url = request == null || request.getUrl() == null
                    ? "" : request.getUrl().toString();
                if (!isWebUrl(url)) {
                    loadError[0] = "Blocked non-web navigation: " + url;
                    if (url.regionMatches(true, 0, "fb://", 0, 5)) tryFallback(view);
                    return true;
                }
                return false;
            }
            private boolean tryFallback(WebView view) {
                // The short share URL often resolves to /groups/<id>/posts/<id>/.
                // Retry that resolved URL on mobile hosts before retrying the short URL.
                if (fallbackIndex[0] == 0) {
                    String current = view.getUrl();
                    if (current != null && current.startsWith("https://")) {
                        String[] hosts = {"m.facebook.com", "touch.facebook.com", "mbasic.facebook.com", "www.facebook.com"};
                        for (String host : hosts) {
                            try {
                                android.net.Uri parsed = android.net.Uri.parse(current);
                                String candidate = parsed.buildUpon().encodedAuthority(host).build().toString();
                                if (!candidate.equals(current) && !fallbackUrls.contains(candidate)) {
                                    fallbackUrls.add(0, candidate);
                                }
                            } catch (Exception ignored) {}
                        }
                    }
                }
                while (fallbackIndex[0] < fallbackUrls.size()) {
                    String next = fallbackUrls.get(fallbackIndex[0]++);
                    if (next.equals(view.getUrl()) || next.equals(finalPageUrl[0])) continue;
                    finalPageUrl[0] = next;
                    loadError[0] = "Retrying public post on fallback host: " + next;
                    view.loadUrl(next);
                    return true;
                }
                return false;
            }
            @Override public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
                if (completed[0] || !isCurrentSearch(generation)) return;
                loadError[0] = "code=" + errorCode + ", description=" + description + ", url=" + failingUrl;
                if (failingUrl != null && failingUrl.startsWith("http") && tryFallback(view)) return;
            }
            @Override public void onReceivedHttpError(WebView view, android.webkit.WebResourceRequest request, android.webkit.WebResourceResponse response) {
                if (request != null && request.isForMainFrame()) {
                    loadError[0] = "HTTP " + response.getStatusCode() + " at " + request.getUrl();
                }
            }
            @Override public void onPageStarted(WebView view, String loadedUrl, Bitmap favicon) {
                super.onPageStarted(view, loadedUrl, favicon);
                String hook = "(function(){if(window.__nezzerHooked)return;window.__nezzerHooked=true;window.__nezzerNetworkLog=window.__nezzerNetworkLog||[];window.__nezzerPipeTrace=window.__nezzerPipeTrace||[];var log=function(o){try{if(window.__nezzerNetworkLog.length<80)window.__nezzerNetworkLog.push(o)}catch(e){}};var pipeLog=function(o){try{if(window.__nezzerPipeTrace.length<40)window.__nezzerPipeTrace.push(o)}catch(e){}};var hookPipe=function(p){try{if(!p||p.__nezzerWrapped)return;p.__nezzerWrapped=true;var om=p.onMessage;if(typeof om==='function')p.onMessage=function(b64){pipeLog({kind:'encoded_message',length:String(b64||'').length,prefix:String(b64||'').slice(0,48)});return om.apply(this,arguments)};var os=p.setOnMessageCallback;if(typeof os==='function')p.setOnMessageCallback=function(cb){var wrapped=cb;if(typeof cb==='function')wrapped=function(data){try{var u=data instanceof ArrayBuffer?new Uint8Array(data):ArrayBuffer.isView(data)?new Uint8Array(data.buffer,data.byteOffset,data.byteLength):null;if(u){var h=[],n=Math.min(u.length,32);for(var i=0;i<n;i++)h.push((u[i]<16?'0':'')+u[i].toString(16));pipeLog({kind:'decoded_callback',type:Object.prototype.toString.call(data),byteLength:u.length,firstBytesHex:h.join('')})}else pipeLog({kind:'decoded_callback',type:Object.prototype.toString.call(data)})}catch(e){pipeLog({kind:'callback_trace_error',message:String(e)})}return cb.apply(this,arguments)};pipeLog({kind:'callback_registered',callbackType:typeof cb});return os.call(this,wrapped)};pipeLog({kind:'pipe_hooked',hasOnMessage:typeof om==='function',hasSetter:typeof os==='function'})}catch(e){pipeLog({kind:'pipe_hook_error',message:String(e)})}};try{var existing=window.WebLitePipe;if(existing)hookPipe(existing);else{var current;Object.defineProperty(window,'WebLitePipe',{configurable:true,enumerable:true,get:function(){return current},set:function(v){current=v;hookPipe(v)}})}}catch(e){pipeLog({kind:'pipe_property_hook_error',message:String(e)})};var f=window.fetch;if(f)window.fetch=function(){var a=arguments;return f.apply(this,a).then(function(r){try{var u=(a[0]&&a[0].url)||a[0]||r.url;r.clone().text().then(function(t){log({kind:'fetch',url:String(u),status:r.status,body:t.slice(0,60000)})}).catch(function(){log({kind:'fetch',url:String(u),status:r.status})})}catch(e){}return r})};var o=XMLHttpRequest.prototype.open,s=XMLHttpRequest.prototype.send;XMLHttpRequest.prototype.open=function(m,u){this.__nz={method:m,url:u};return o.apply(this,arguments)};XMLHttpRequest.prototype.send=function(){this.addEventListener('load',function(){try{var t=this.responseType===''||this.responseType==='text'?this.responseText:'['+this.responseType+']';log({kind:'xhr',method:this.__nz&&this.__nz.method,url:this.responseURL||(this.__nz&&this.__nz.url),status:this.status,body:String(t).slice(0,60000)})}catch(e){} });return s.apply(this,arguments)}})();";
                view.evaluateJavascript(hook, null);
            }
            @Override public void onPageFinished(WebView view, String loadedUrl) {
                if (completed[0] || !isCurrentSearch(generation)) return;
                finalPageUrl[0] = loadedUrl;
                if (loadedUrl != null && loadedUrl.startsWith("chrome-error://")) {
                    if (tryFallback(view)) return;
                    pageTitle[0] = "WebView navigation failed: " + loadError[0];
                    return;
                }
                handler.postDelayed(collectPass[0], 1800);
            }
        });
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        // Let Facebook load the same image resources its responsive page expects.
        settings.setLoadsImagesAutomatically(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);
        settings.setSupportMultipleWindows(false);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        // Match the desktop Chromium profile used by the successful GitHub browser probe.
        settings.setUserAgentString("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36");
        handler.postDelayed(() -> {
            if (completed[0] || !isCurrentSearch(generation)) return;
            completed[0] = true;
            cleanup.run();
            if (!isCurrentSearch(generation)) return;
            progress.setVisibility(View.GONE);
            JSONObject report = new JSONObject();
            try {
                report.put("input", link);
                report.put("strategy", "facebook_source_code_only_attached_story_photos");
                report.put("login_requested", false);
                report.put("webview_visible", false);
                report.put("browser_passes", pass[0]);
                report.put("browser_image_count", collected.size());                report.put("page_title", pageTitle[0]);
                report.put("final_url", finalPageUrl[0]);
                report.put("webview_load_error", loadError[0]);
                report.put("fallback_hosts_tried", fallbackIndex[0]);
                report.put("source_analysis_only", true);
                report.put("source_code_length", sourceLength[0]);
                report.put("timeout", true);
            } catch (Exception ignored) {}
            lastReport = report.toString();
            copyReportButton.setText("نسخ تقرير التشخيص");
            copyReportButton.setVisibility(View.VISIBLE);
            status.setText("انتهت مهلة تحميل منشور Facebook دون استخراج الصور. انسخ تقرير التشخيص.");
        }, 50000);
        webView.loadUrl(link);
    }

    private boolean isInstagramPhotoPost(String value) {
        try {
            Uri uri = Uri.parse(value);
            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(java.util.Locale.US);
            String path = uri.getPath() == null ? "" : uri.getPath();
            return (host.equals("instagram.com") || host.endsWith(".instagram.com"))
                && path.matches("/p/[^/]+/?");
        } catch (Exception ignored) {
            return false;
        }
    }

    // Instagram may serve a login overlay while still rendering public post media
    // in the browser. Use an isolated, invisible WebView as a final photo-post fallback.
    private void extractInstagramPhotosWithWebView(String link, String previousReport, long generation) {
        if (!isCurrentSearch(generation)) return;
        final WebView webView = new WebView(this);
        activeInstagramWebView = webView;
        final boolean[] completed = { false };
        final Handler handler = new Handler(Looper.getMainLooper());
        activeInstagramHandler = handler;
        webView.setVisibility(View.INVISIBLE);
        webView.setAlpha(0f);
        ViewGroup decor = (ViewGroup) getWindow().getDecorView();
        decor.addView(webView, new ViewGroup.LayoutParams(1, 1));
        webView.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView view, String loadedUrl) {
                handler.postDelayed(() -> {
                    if (completed[0] || !isCurrentSearch(generation)) return;
                    String javascript = "(function(){"
                        + "var out=[],seen={};"
                        + "function add(u){if(!u)return;try{u=new URL(u,location.href).href;"
                        + "var x=new URL(u),h=x.hostname.toLowerCase(),p=x.pathname.toLowerCase();"
                        + "if(!(h.endsWith('cdninstagram.com')||h.endsWith('fbcdn.net')))return;"
                        + "if(p.indexOf('rsrc.php')>=0||p.indexOf('/profile_pic')>=0)return;"
                        + "if(!(p.indexOf('/t51.')>=0||p.indexOf('/t39.')>=0||/\\\\.(jpg|jpeg|png|webp|avif)$/i.test(p)))return;"
                        + "var key=x.origin+x.pathname;if(!seen[key]){seen[key]=1;out.push(u);}}catch(e){}}"
                        + "var root=document.querySelector('article')||document;"
                        + "root.querySelectorAll('img').forEach(function(e){"
                        + "if(e.naturalWidth>=180&&e.naturalHeight>=180)add(e.currentSrc||e.src);"
                        + "var ss=e.getAttribute('srcset')||'';ss.split(',').forEach(function(v){add(v.trim().split(' ')[0])});});"
                        + "var buttons=Array.from(document.querySelectorAll('button,[role=button]'));"
                        + "var next=buttons.find(function(b){var a=((b.getAttribute('aria-label')||'')+' '+(b.innerText||'')).toLowerCase();"
                        + "return /next|التالي|suivant|siguiente|weiter|次へ/.test(a)&&b.getClientRects().length;});"
                        + "if(next)next.click();"
                        + "return JSON.stringify({urls:out,next:!!next});})()";
                    final List<String> collectedImages = new ArrayList<>();
                    final int[] carouselPass = { 0 };
                    final boolean[] finished = { false };
                    final Runnable[] collectPass = new Runnable[1];
                    collectPass[0] = () -> {
                        if (finished[0] || completed[0] || !isCurrentSearch(generation)) return;
                        view.evaluateJavascript(javascript, value -> {
                            if (!isCurrentSearch(generation)) return;
                            try {
                                Object decoded = new org.json.JSONTokener(value).nextValue();
                                JSONObject result = decoded instanceof String
                                    ? new JSONObject((String) decoded) : (JSONObject) decoded;
                                JSONArray found = result.optJSONArray("urls");
                                if (found != null) {
                                    for (int i = 0; i < found.length(); i++) {
                                        String candidate = found.optString(i, "");
                                        if (!candidate.isEmpty() && !collectedImages.contains(candidate)) {
                                            collectedImages.add(candidate);
                                        }
                                    }
                                }
                            } catch (Exception ignored) {}
                            carouselPass[0]++;
                            if (carouselPass[0] < 10) {
                                handler.postDelayed(collectPass[0], 750);
                                return;
                            }
                            finished[0] = true;
                            completed[0] = true;
                            handler.removeCallbacksAndMessages(null);
                            webView.stopLoading();
                            if (webView.getParent() instanceof ViewGroup) ((ViewGroup) webView.getParent()).removeView(webView);
                            webView.destroy();
                            if (activeInstagramWebView == webView) activeInstagramWebView = null;
                            if (activeInstagramHandler == handler) activeInstagramHandler = null;
                            if (!isCurrentSearch(generation)) return;
                            if (!collectedImages.isEmpty()) {
                                lastReport = previousReport;
                                copyReportButton.setText("نسخ تقرير التشخيص");
                                copyReportButton.setVisibility(View.VISIBLE);
                                status.setText("تم العثور على " + collectedImages.size()
                                    + " صورة مختلفة من منشور Instagram. اضغط لإرسال الصورة إلى Nezzer.");
                                showImages(collectedImages);
                            } else {
                                lastReport = previousReport;
                                copyReportButton.setText("نسخ تقرير التشخيص");
                                copyReportButton.setVisibility(View.VISIBLE);
                                status.setText("لم يعرض Instagram روابط صور المنشور داخل المتصفح. انسخ تقرير التشخيص وأرسله هنا.");
                            }
                        });
                    };
                    handler.postDelayed(collectPass[0], 1800);
                }, 1800);
            }
        });
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setLoadsImagesAutomatically(true);
        settings.setUserAgentString("Mozilla/5.0 (Linux; Android 15; SM-G9910) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36");
        handler.postDelayed(() -> {
            if (completed[0] || !isCurrentSearch(generation)) return;
            completed[0] = true;
            webView.stopLoading();
            if (webView.getParent() instanceof ViewGroup) ((ViewGroup) webView.getParent()).removeView(webView);
            webView.destroy();
            if (activeInstagramWebView == webView) activeInstagramWebView = null;
            if (activeInstagramHandler == handler) activeInstagramHandler = null;
            if (!isCurrentSearch(generation)) return;
            lastReport = previousReport;
            copyReportButton.setText("نسخ تقرير التشخيص");
            copyReportButton.setVisibility(View.VISIBLE);
            status.setText("انتهت مهلة تحميل Instagram دون استخراج الصور. انسخ تقرير التشخيص وأرسله هنا.");
        }, 25000);
        webView.loadUrl(link);
    }

    private void showImages(List<String> urls) {
        final long generation = searchGeneration;
        if (!isCurrentSearch(generation)) return;
        grid.removeAllViews();
        currentSearchImageUrls.clear();
        if (urls != null) currentSearchImageUrls.addAll(urls);
        currentSearchLocalImages.clear();
        searchAllButton.setVisibility(currentSearchImageUrls.isEmpty() ? View.GONE : View.VISIBLE);
        for (String imageUrl : urls) {
            ImageView image = new ImageView(this);
            image.setBackgroundColor(Color.rgb(230, 233, 239));
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            GridLayout.LayoutParams params = new GridLayout.LayoutParams();
            params.width = dp(104); params.height = dp(116);
            params.setMargins(dp(3), dp(3), dp(3), dp(3));
            grid.addView(image, params);
            image.setOnClickListener(v -> downloadAndPreview(imageUrl));
            submitSearchTask(generation, () -> {
                Bitmap bitmap = loadBitmap(imageUrl, generation);
                if (bitmap != null) runOnUiThread(() -> {
                    if (isCurrentSearch(generation) && image.getParent() == grid) image.setImageBitmap(bitmap);
                    else if (!bitmap.isRecycled()) bitmap.recycle();
                });
            });
        }
    }


    // Keep the original TikTok entry point while sharing the frame decoder with Facebook.
    private void processTikTokVideo(List<String> addresses, JSONObject videoHeaders, String downloadedVideoPath) {
        processTikTokVideo(addresses, videoHeaders, downloadedVideoPath, new ArrayList<>(), searchGeneration);
    }

    // Decode a downloaded video and optionally display its original Facebook cover first.
    private void processTikTokVideo(List<String> addresses, JSONObject videoHeaders,
                                    String downloadedVideoPath, List<String> coverUrls, long generation) {
        final String inputLink = linkInput.getText().toString().trim();
        submitSearchTask(generation, () -> {
            File videoFile = null;
            MediaMetadataRetriever retriever = new MediaMetadataRetriever();
            activeVideoRetriever = retriever;
            List<File> frames = new ArrayList<>();
            JSONObject videoDiagnostics = new JSONObject();
            try {
                requireCurrentSearch(generation);
                File searchFolder = new File(getCacheDir(), "search-" + generation);
                File videoFolder = new File(searchFolder, "video");
                if (!videoFolder.exists() && !videoFolder.mkdirs()) {
                    throw new Exception("تعذر إنشاء مجلد الفيديو المؤقت.");
                }
                String lastCandidateError = "لم يُرجع الموقع رابط فيديو صالحاً.";
                boolean validVideoFound = false;
                int candidateIndex = 0;
                if (downloadedVideoPath != null && !downloadedVideoPath.isEmpty()) {
                    File localDownload = new File(downloadedVideoPath);
                    if (localDownload.isFile() && localDownload.length() >= 1024) {
                        videoFile = localDownload;
                        validVideoFound = true;
                        videoDiagnostics.put("download_method", "yt_dlp_python_native");
                        videoDiagnostics.put("downloaded_bytes", localDownload.length());
                    } else {
                        throw new Exception("لم يُنشئ yt-dlp ملف فيديو محلياً صالحاً.");
                    }
                }
                if (!validVideoFound) {
                for (String address : addresses) {
                    requireCurrentSearch(generation);
                    candidateIndex++;
                    HttpURLConnection connection = null;
                    File candidateFile = new File(videoFolder,
                        "source-" + System.currentTimeMillis() + "-" + candidateIndex + ".mp4");
                    try {
                        URL videoUrl = new URL(address);
                        connection = (HttpURLConnection) videoUrl.openConnection();
                        activeConnections.add(connection);
                        requireCurrentSearch(generation);
                        connection.setConnectTimeout(15000);
                        connection.setReadTimeout(30000);
                        connection.setInstanceFollowRedirects(true);
                        connection.setRequestProperty("User-Agent",
                            "Mozilla/5.0 (Linux; Android 15; SM-G9910) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36");
                        connection.setRequestProperty("Referer", inputLink.toLowerCase().contains("youtube") || inputLink.contains("youtu.be")
                            ? "https://www.youtube.com/" : "https://www.tiktok.com/");
                        connection.setRequestProperty("Accept", "*/*");
                        connection.setRequestProperty("Accept-Encoding", "identity");
                        java.util.Iterator<String> headerNames = videoHeaders.keys();
                        while (headerNames.hasNext()) {
                            String headerName = headerNames.next();
                            String headerValue = videoHeaders.optString(headerName, "");
                            if (!headerValue.isEmpty()
                                    && !headerName.equalsIgnoreCase("Host")
                                    && !headerName.equalsIgnoreCase("Content-Length")) {
                                connection.setRequestProperty(headerName, headerValue);
                            }
                        }
                        connection.connect();
                        int responseCode = connection.getResponseCode();
                        String responseType = connection.getContentType();
                        String finalVideoUrl = connection.getURL().toString();
                        videoDiagnostics.put("candidate_count", addresses.size());
                        videoDiagnostics.put("candidate_tried", candidateIndex);
                        videoDiagnostics.put("download_http_status", responseCode);
                        videoDiagnostics.put("download_content_type", responseType == null ? "" : responseType);
                        videoDiagnostics.put("download_final_url_host", new URL(finalVideoUrl).getHost());
                        videoDiagnostics.put("download_content_length_header", connection.getContentLengthLong());
                        if (responseCode < 200 || responseCode >= 300) {
                            lastCandidateError = "HTTP " + responseCode;
                            continue;
                        }
                        long contentLength = connection.getContentLengthLong();
                        if (contentLength > 100L * 1024L * 1024L) {
                            lastCandidateError = "تجاوز حجم الفيديو حد 100MB.";
                            continue;
                        }
                        long total = 0;
                        try (InputStream input = connection.getInputStream();
                             FileOutputStream output = new FileOutputStream(candidateFile)) {
                            byte[] buffer = new byte[32768];
                            int count;
                            while ((count = input.read(buffer)) != -1) {
                                requireCurrentSearch(generation);
                                total += count;
                                if (total > 100L * 1024L * 1024L) {
                                    throw new Exception("تجاوز الفيديو حد 100MB.");
                                }
                                output.write(buffer, 0, count);
                            }
                        }
                        videoDiagnostics.put("downloaded_bytes", total);
                        byte[] signature = new byte[16];
                        int signatureLength;
                        try (InputStream check = new java.io.FileInputStream(candidateFile)) {
                            signatureLength = check.read(signature);
                        }
                        StringBuilder signatureHex = new StringBuilder();
                        for (int i = 0; i < Math.max(0, signatureLength); i++) {
                            if (i > 0) signatureHex.append(' ');
                            signatureHex.append(String.format(java.util.Locale.US, "%02x", signature[i] & 0xff));
                        }
                        videoDiagnostics.put("file_header_hex", signatureHex.toString());
                        boolean hasMp4Ftyp = signatureLength >= 8
                            && signature[4] == 'f' && signature[5] == 't'
                            && signature[6] == 'y' && signature[7] == 'p';
                        videoDiagnostics.put("mp4_ftyp_signature", hasMp4Ftyp);
                        if (total >= 1024 && hasMp4Ftyp) {
                            videoFile = candidateFile;
                            validVideoFound = true;
                            break;
                        }
                        lastCandidateError = responseType != null && responseType.toLowerCase().contains("html")
                            ? "أعاد الرابط صفحة HTML بدلاً من الفيديو."
                            : "الاستجابة ليست ملف MP4 صالحاً.";
                        candidateFile.delete();
                    } catch (Exception candidateError) {
                        lastCandidateError = candidateError.getMessage() == null
                            ? candidateError.getClass().getSimpleName() : candidateError.getMessage();
                        candidateFile.delete();
                    } finally {
                        if (connection != null) {
                            activeConnections.remove(connection);
                            connection.disconnect();
                        }
                    }
                }
                if (!validVideoFound) {
                    videoDiagnostics.put("video_candidates_exhausted", true);
                    throw new Exception("لم ينجح أي رابط فيديو بديل: " + lastCandidateError);
                }
                }

                retriever.setDataSource(videoFile.getAbsolutePath());
                videoDiagnostics.put("media_retriever", "setDataSource_ok");
                String durationValue = retriever.extractMetadata(
                    MediaMetadataRetriever.METADATA_KEY_DURATION);
                long durationMs = durationValue == null ? 0 : Long.parseLong(durationValue);
                if (durationMs < 500) throw new Exception("تعذر قراءة مدة الفيديو.");

                File imageFolder = new File(searchFolder, "images");
                if (!imageFolder.exists() && !imageFolder.mkdirs()) {
                    throw new Exception("تعذر إنشاء مجلد الصور المؤقت.");
                }
                // Keep one retriever and one sequential pass. Increase the sampling
                // interval with video duration to avoid decoding excessive frames.
                // A 2-minute video samples about once per second; longer videos
                // progressively use wider intervals (roughly 120 samples per video).
                final long sampleIntervalMs = Math.max(1000L, durationMs / 120L);
                final long minimumFrameGapMs = Math.max(1500L, sampleIntervalMs);
                List<FrameCandidate> selectedCandidates = new ArrayList<>();
                int sampledFrames = 0;
                int rejectedSimilarFrames = 0;
                boolean firstTenSecondsShown = false;
                boolean incrementalDisplayStarted = false;
                final long initialWindowMs = Math.min(10000L, durationMs);
                // Sample the opening ten seconds densely, then use the adaptive
                // interval for the remainder of the video.
                for (long positionMs = 0; positionMs < durationMs;
                        positionMs += (positionMs < initialWindowMs ? 1000L : sampleIntervalMs)) {
                    requireCurrentSearch(generation);
                    List<FrameCandidate> current = new ArrayList<>(1);
                    addVideoFrameCandidate(retriever, imageFolder, current, positionMs, 0);
                    if (current.isEmpty()) continue;
                    FrameCandidate candidate = current.get(0);
                    sampledFrames++;

                    boolean reject = false;
                    long candidateMinimumGapMs = candidate.timeMs < initialWindowMs
                        ? 1500L : minimumFrameGapMs;
                    for (FrameCandidate accepted : selectedCandidates) {
                        if (candidate.timeMs - accepted.timeMs < candidateMinimumGapMs
                                || isSimilarFrame(accepted.signature, candidate.signature)) {
                            reject = true;
                            break;
                        }
                    }
                    if (reject) {
                        if (candidate.bitmap != null) candidate.bitmap.recycle();
                        rejectedSimilarFrames++;
                        continue;
                    }

                    saveVideoFrameCandidate(candidate, imageFolder, 85);
                    selectedCandidates.add(candidate);
                    frames.add(candidate.file);

                    // Once the first ten seconds have been scanned, publish that
                    // opening batch immediately while the same worker continues
                    // extracting the rest of the video.
                    if (!firstTenSecondsShown && positionMs >= initialWindowMs) {
                        firstTenSecondsShown = true;
                        incrementalDisplayStarted = true;
                        List<File> openingFrames = new ArrayList<>(frames);
                        runOnUiThread(() -> {
                            if (!isCurrentSearch(generation)) return;
                            if (coverUrls != null && !coverUrls.isEmpty()) {
                                showVideoMedia(coverUrls, openingFrames);
                            } else {
                                showLocalFrames(openingFrames);
                            }
                            status.setText("عُرضت لقطات أول 10 ثوانٍ. جارٍ إكمال استخراج بقية الفيديو...");
                        });
                    } else if (firstTenSecondsShown) {
                        File readyFrame = candidate.file;
                        runOnUiThread(() -> {
                            if (isCurrentSearch(generation)) addVideoFrameThumbnail(readyFrame);
                        });
                    }
                }

                // Include the exact final frame if it was not sampled by the interval.
                if (durationMs > 0 && (durationMs - 1) % sampleIntervalMs != 0) {
                    List<FrameCandidate> current = new ArrayList<>(1);
                    addVideoFrameCandidate(retriever, imageFolder, current,
                        durationMs - 1, 0);
                    if (!current.isEmpty()) {
                        FrameCandidate candidate = current.get(0);
                        sampledFrames++;
                        boolean reject = false;
                        long candidateMinimumGapMs = candidate.timeMs < initialWindowMs
                            ? 1500L : minimumFrameGapMs;
                        for (FrameCandidate accepted : selectedCandidates) {
                            if (candidate.timeMs - accepted.timeMs < candidateMinimumGapMs
                                    || isSimilarFrame(accepted.signature, candidate.signature)) {
                                reject = true;
                                break;
                            }
                        }
                        if (reject) {
                            if (candidate.bitmap != null) candidate.bitmap.recycle();
                            rejectedSimilarFrames++;
                        } else {
                            saveVideoFrameCandidate(candidate, imageFolder, 85);
                            selectedCandidates.add(candidate);
                            frames.add(candidate.file);
                            if (firstTenSecondsShown) {
                                File readyFrame = candidate.file;
                                runOnUiThread(() -> addVideoFrameThumbnail(readyFrame));
                            }
                        }
                    }
                }

                videoDiagnostics.put("frame_sample_interval_ms", sampleIntervalMs);
                videoDiagnostics.put("minimum_frame_time_gap_ms", minimumFrameGapMs);
                videoDiagnostics.put("parallel_segments", 1);
                videoDiagnostics.put("parallel_processing", false);
                videoDiagnostics.put("frame_selection_strategy",
                    "single_retriever_adaptive_interval_in_memory_dedup_then_one_shot_display");
                videoDiagnostics.put("frames_sampled", sampledFrames);
                videoDiagnostics.put("similar_or_near_frames_rejected", rejectedSimilarFrames);
                videoDiagnostics.put("frames_selected", selectedCandidates.size());
                videoDiagnostics.put("initial_display_window_ms", initialWindowMs);
                videoDiagnostics.put("initial_frames_displayed_during_extraction", incrementalDisplayStarted);
                if (frames.isEmpty()) {
                    throw new Exception("لم نعثر على لقطات واضحة ومختلفة داخل الفيديو.");
                }
                List<File> readyFrames = new ArrayList<>(frames);
                final boolean didIncrementalDisplay = incrementalDisplayStarted;
                runOnUiThread(() -> {
                    if (!isCurrentSearch(generation)) return;
                    progress.setVisibility(View.GONE);
                    if (!didIncrementalDisplay) {
                        if (coverUrls != null && !coverUrls.isEmpty()) {
                            showVideoMedia(coverUrls, readyFrames);
                        } else {
                            showLocalFrames(readyFrames);
                        }
                    }
                    status.setText("اكتمل استخراج الفيديو: " + readyFrames.size()
                        + " لقطة ذكية. جميع اللقطات متاحة للإرسال إلى Nezzer.");
                });
            } catch (Exception e) {
                if (!isCurrentSearch(generation) || e instanceof InterruptedException
                        || Thread.currentThread().isInterrupted()) return;
                for (File frame : frames) {
                    try { frame.delete(); } catch (Exception ignored) {}
                }
                try {
                    videoDiagnostics.put("media_retriever_error", e.getClass().getName() + ": " + e.getMessage());
                    videoDiagnostics.put("video_file_exists", videoFile != null && videoFile.exists());
                    videoDiagnostics.put("video_file_size_after_error",
                        videoFile != null && videoFile.exists() ? videoFile.length() : 0);
                    JSONObject report = new JSONObject();
                    report.put("input", inputLink);
                    report.put("error", e.getMessage() == null ? e.getClass().getName() : e.getMessage());
                    report.put("diagnostics", videoDiagnostics);
                    lastReport = report.toString();
                } catch (Exception ignored) {
                    lastReport = "TikTok video processing error: " + e;
                }
                runOnUiThread(() -> {
                    if (!isCurrentSearch(generation)) return;
                    progress.setVisibility(View.GONE);
                    copyReportButton.setText("نسخ تقرير التشخيص");
                    copyReportButton.setVisibility(View.VISIBLE);
                    if (coverUrls != null && !coverUrls.isEmpty()) {
                        status.setText("تم الاحتفاظ بصورة غلاف Facebook، لكن تعذر استخراج لقطات الفيديو: "
                            + e.getMessage());
                        showImages(coverUrls);
                    } else {
                        status.setText("تعذر استخراج لقطات الفيديو: " + e.getMessage()
                            + "\\nانسخ تقرير التشخيص وأرسله لتحديد سبب المشكلة.");
                    }
                });
            } finally {
                if (activeVideoRetriever == retriever) activeVideoRetriever = null;
                try { retriever.release(); } catch (Exception ignored) {}
                if (videoFile != null) {
                    try { videoFile.delete(); } catch (Exception ignored) {}
                }
            }
        });
    }

    private void addVideoFrameCandidate(MediaMetadataRetriever retriever,
            File imageFolder, List<FrameCandidate> results,
            long positionMs, int segmentId) throws Exception {
        Bitmap frame = retriever.getFrameAtTime(
            positionMs * 1000L, MediaMetadataRetriever.OPTION_CLOSEST);
        if (frame == null) return;
        boolean retained = false;
        try {
            if (frame.getWidth() < 160 || frame.getHeight() < 160
                    || !isUsefulFrame(frame)) return;
            int[] signature = getFrameSignature(frame);
            results.add(new FrameCandidate(positionMs, null, signature, frame));
            retained = true;
        } finally {
            if (!retained && !frame.isRecycled()) frame.recycle();
        }
    }

    private void saveVideoFrameCandidate(FrameCandidate candidate,
            File imageFolder, int quality) throws Exception {
        Bitmap frame = candidate.bitmap;
        if (frame == null) throw new IllegalStateException("Missing decoded frame");
        File frameFile = new File(imageFolder,
            "video-frame-0-" + candidate.timeMs + "-" + System.nanoTime() + ".jpg");
        try (FileOutputStream output = new FileOutputStream(frameFile)) {
            if (!frame.compress(Bitmap.CompressFormat.JPEG, quality, output)) {
                frameFile.delete();
                throw new Exception("تعذر حفظ إحدى لقطات الفيديو.");
            }
        } finally {
            frame.recycle();
            candidate.bitmap = null;
        }
        candidate.file = frameFile;
    }

    private List<FrameCandidate> selectDistinctCandidates(
            List<FrameCandidate> candidates, long minimumGapMs) {
        List<FrameCandidate> selected = new ArrayList<>();
        for (FrameCandidate candidate : candidates) {
            boolean reject = false;
            for (FrameCandidate accepted : selected) {
                if (candidate.timeMs - accepted.timeMs < minimumGapMs
                        || isSimilarFrame(accepted.signature, candidate.signature)) {
                    reject = true;
                    break;
                }
            }
            if (!reject) selected.add(candidate);
        }
        return selected;
    }

    // Reject near-black, near-white and visually flat frames.
    private boolean isUsefulFrame(Bitmap bitmap) {
        Bitmap small = Bitmap.createScaledBitmap(bitmap, 32, 32, true);
        int[] pixels = new int[32 * 32];
        small.getPixels(pixels, 0, 32, 0, 0, 32, 32);
        if (small != bitmap) small.recycle();
        double sum = 0, sumSq = 0, edges = 0;
        for (int y = 0; y < 32; y++) {
            for (int x = 0; x < 32; x++) {
                int color = pixels[y * 32 + x];
                double gray = 0.299 * Color.red(color)
                    + 0.587 * Color.green(color) + 0.114 * Color.blue(color);
                sum += gray;
                sumSq += gray * gray;
                if (x > 0) {
                    int left = pixels[y * 32 + x - 1];
                    double leftGray = 0.299 * Color.red(left)
                        + 0.587 * Color.green(left) + 0.114 * Color.blue(left);
                    edges += Math.abs(gray - leftGray);
                }
                if (y > 0) {
                    int above = pixels[(y - 1) * 32 + x];
                    double aboveGray = 0.299 * Color.red(above)
                        + 0.587 * Color.green(above) + 0.114 * Color.blue(above);
                    edges += Math.abs(gray - aboveGray);
                }
            }
        }
        double mean = sum / pixels.length;
        double variance = sumSq / pixels.length - mean * mean;
        double edgeMean = edges / (32 * 32 * 2);
        return mean > 18 && mean < 246 && variance > 35 && edgeMean > 2.0;
    }

    private int[] getFrameSignature(Bitmap frame) {
        Bitmap small = Bitmap.createScaledBitmap(frame, 8, 8, true);
        int[] pixels = new int[64];
        small.getPixels(pixels, 0, 8, 0, 0, 8, 8);
        if (small != frame) small.recycle();
        int[] signature = new int[64];
        for (int i = 0; i < 64; i++) {
            int color = pixels[i];
            signature[i] = (int) (0.299 * Color.red(color)
                + 0.587 * Color.green(color) + 0.114 * Color.blue(color));
        }
        return signature;
    }

    private boolean isSimilarFrame(int[] first, int[] second) {
        double difference = 0;
        for (int i = 0; i < 64; i++) {
            difference += Math.abs(first[i] - second[i]);
        }
        // A lower threshold is stricter about declaring two frames duplicates.
        return difference / 64.0 < 4.0;
    }

    private void addVideoFrameThumbnail(File frame) {
        ImageView image = new ImageView(this);
        image.setBackgroundColor(Color.rgb(230, 233, 239));
        image.setScaleType(ImageView.ScaleType.CENTER_CROP);
        GridLayout.LayoutParams params = new GridLayout.LayoutParams();
        params.width = dp(104);
        params.height = dp(116);
        params.setMargins(dp(3), dp(3), dp(3), dp(3));
        grid.addView(image, params);

        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inSampleSize = 2;
        Bitmap bitmap = BitmapFactory.decodeFile(frame.getAbsolutePath(), options);
        if (bitmap != null) image.setImageBitmap(bitmap);
        image.setOnClickListener(v -> previewLocalFrame(frame));
    }

    private void showVideoMedia(List<String> coverUrls, List<File> frames) {
        final long generation = searchGeneration;
        if (!isCurrentSearch(generation)) return;
        grid.removeAllViews();
        currentSearchImageUrls.clear();
        if (coverUrls != null) currentSearchImageUrls.addAll(coverUrls);
        currentSearchLocalImages.clear();
        if (frames != null) currentSearchLocalImages.addAll(frames);
        searchAllButton.setVisibility(currentSearchImageUrls.isEmpty() && currentSearchLocalImages.isEmpty()
                ? View.GONE : View.VISIBLE);
        for (String imageUrl : coverUrls) {
            ImageView image = new ImageView(this);
            image.setBackgroundColor(Color.rgb(230, 233, 239));
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            GridLayout.LayoutParams params = new GridLayout.LayoutParams();
            params.width = dp(104);
            params.height = dp(116);
            params.setMargins(dp(3), dp(3), dp(3), dp(3));
            grid.addView(image, params);
            image.setOnClickListener(v -> downloadAndPreview(imageUrl));
            submitSearchTask(generation, () -> {
                Bitmap bitmap = loadBitmap(imageUrl, generation);
                if (bitmap != null) runOnUiThread(() -> {
                    if (isCurrentSearch(generation) && image.getParent() == grid) image.setImageBitmap(bitmap);
                    else if (!bitmap.isRecycled()) bitmap.recycle();
                });
            });
        }
        for (File frame : frames) {
            ImageView image = new ImageView(this);
            image.setBackgroundColor(Color.rgb(230, 233, 239));
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            GridLayout.LayoutParams params = new GridLayout.LayoutParams();
            params.width = dp(104);
            params.height = dp(116);
            params.setMargins(dp(3), dp(3), dp(3), dp(3));
            grid.addView(image, params);
            Bitmap bitmap = BitmapFactory.decodeFile(frame.getAbsolutePath());
            if (bitmap != null) image.setImageBitmap(bitmap);
            image.setOnClickListener(v -> previewLocalFrame(frame));
        }
    }

    private void showLocalFrames(List<File> frames) {
        if (!isCurrentSearch(searchGeneration)) return;
        grid.removeAllViews();
        currentSearchImageUrls.clear();
        currentSearchLocalImages.clear();
        if (frames != null) currentSearchLocalImages.addAll(frames);
        searchAllButton.setVisibility(currentSearchLocalImages.isEmpty() ? View.GONE : View.VISIBLE);
        for (File frame : frames) {
            ImageView image = new ImageView(this);
            image.setBackgroundColor(Color.rgb(230, 233, 239));
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            GridLayout.LayoutParams params = new GridLayout.LayoutParams();
            params.width = dp(104);
            params.height = dp(116);
            params.setMargins(dp(3), dp(3), dp(3), dp(3));
            grid.addView(image, params);
            Bitmap bitmap = BitmapFactory.decodeFile(frame.getAbsolutePath());
            if (bitmap != null) image.setImageBitmap(bitmap);
            image.setOnClickListener(v -> previewLocalFrame(frame));
        }
    }

    private void previewLocalFrame(File frame) {
        if (frame == null || !frame.exists()) {
            status.setText("الصورة غير متاحة.");
            return;
        }
        showImagePreview(frame);
    }

    private void showImagePreview(File imageFile) {
        try {
            // FileProvider is intentionally limited to cache/images/.
            // Video frames live in cache/search-N/images/, so copy them
            // into the configured sharing directory before creating a URI.
            File shareDir = new File(getCacheDir(), "images");
            if (!shareDir.exists() && !shareDir.mkdirs()) {
                throw new Exception("تعذر تجهيز مجلد المشاركة.");
            }
            if (!imageFile.getCanonicalFile().getParentFile().equals(shareDir.getCanonicalFile())) {
                String extension = imageFile.getName().toLowerCase(java.util.Locale.ROOT).endsWith(".png")
                    ? ".png" : ".jpg";
                File sharedCopy = new File(shareDir,
                    "shared-" + System.currentTimeMillis() + extension);
                try (InputStream input = new FileInputStream(imageFile);
                     FileOutputStream output = new FileOutputStream(sharedCopy)) {
                    byte[] buffer = new byte[16384];
                    int count;
                    while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                }
                imageFile = sharedCopy;
            }
            final File previewFile = imageFile;
            int maxHeight = (int) (getResources().getDisplayMetrics().heightPixels * 0.68f);
            int maxWidth = getResources().getDisplayMetrics().widthPixels - dp(48);
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(previewFile.getAbsolutePath(), bounds);
            BitmapFactory.Options decodeOptions = new BitmapFactory.Options();
            decodeOptions.inSampleSize = 1;
            while (bounds.outWidth / decodeOptions.inSampleSize > maxWidth * 2
                    || bounds.outHeight / decodeOptions.inSampleSize > maxHeight * 2) {
                decodeOptions.inSampleSize *= 2;
            }
            Bitmap bitmap = BitmapFactory.decodeFile(previewFile.getAbsolutePath(), decodeOptions);
            if (bitmap == null) throw new Exception("تعذر فتح ملف الصورة.");
            LinearLayout content = new LinearLayout(this);
            content.setOrientation(LinearLayout.VERTICAL);
            content.setPadding(dp(8), dp(8), dp(8), dp(4));

            ImageView preview = new ImageView(this);
            preview.setImageBitmap(bitmap);
            preview.setAdjustViewBounds(true);
            preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
            content.addView(preview, new LinearLayout.LayoutParams(-1, maxHeight));

            android.net.Uri uri = FileProvider.getUriForFile(
                this, getPackageName() + ".provider", previewFile);
            android.app.AlertDialog dialog = new android.app.AlertDialog.Builder(this)
                .setTitle("معاينة الصورة")
                .setView(content)
                .setPositiveButton("مشاركة", (d, which) -> shareImage(uri))
                .setNeutralButton("إرسال إلى Nezzer", (d, which) -> sendToNezzer(uri))
                .setNegativeButton("إغلاق", null)
                .create();
            dialog.setOnDismissListener(d -> {
                if (!bitmap.isRecycled()) bitmap.recycle();
            });
            dialog.show();
        } catch (Exception e) {
            status.setText("تعذر فتح الصورة: " + e.getMessage());
        }
    }

    private void downloadAndPreview(String address) {
        final long generation = searchGeneration;
        status.setText("جارٍ تجهيز الصورة للمعاينة...");
        submitSearchTask(generation, () -> {
            HttpURLConnection connection = null;
            File target = null;
            try {
                connection = (HttpURLConnection) new URL(address).openConnection();
                activeConnections.add(connection);
                requireCurrentSearch(generation);
                connection.setConnectTimeout(15000);
                connection.setReadTimeout(25000);
                connection.setRequestProperty("User-Agent",
                    "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/125 Mobile Safari/537.36");
                connection.connect();
                requireCurrentSearch(generation);
                File folder = new File(getCacheDir(), "images");
                if (!folder.exists() && !folder.mkdirs()) {
                    throw new Exception("تعذر إنشاء مجلد مؤقت");
                }
                String type = connection.getContentType();
                String extension = type != null && type.toLowerCase(java.util.Locale.ROOT).contains("png")
                    ? ".png" : ".jpg";
                target = new File(folder, "nezzer-image-" + System.currentTimeMillis() + extension);
                try (InputStream input = connection.getInputStream();
                     FileOutputStream output = new FileOutputStream(target)) {
                    byte[] buffer = new byte[16384];
                    int count;
                    while ((count = input.read(buffer)) != -1) {
                        requireCurrentSearch(generation);
                        output.write(buffer, 0, count);
                    }
                }
                requireCurrentSearch(generation);
                File readyImage = target;
                runOnUiThread(() -> {
                    if (isCurrentSearch(generation)) showImagePreview(readyImage);
                });
            } catch (Exception e) {
                if (target != null) try { target.delete(); } catch (Exception ignored) {}
                if (isCurrentSearch(generation)) runOnUiThread(() -> {
                    if (isCurrentSearch(generation)) {
                        status.setText("تعذر تجهيز الصورة: " + e.getMessage());
                    }
                });
            } finally {
                if (connection != null) {
                    activeConnections.remove(connection);
                    connection.disconnect();
                }
            }
        });
    }

    private void shareImage(Uri uri) {
        android.content.Intent intent = new android.content.Intent(android.content.Intent.ACTION_SEND);
        intent.setType("image/*");
        intent.putExtra(android.content.Intent.EXTRA_STREAM, uri);
        intent.addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION);
        startActivity(android.content.Intent.createChooser(intent, "مشاركة الصورة"));
        status.setText("اختر التطبيق الذي تريد مشاركة الصورة معه.");
    }

    private Bitmap loadBitmap(String address, long generation) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(address).openConnection();
            activeConnections.add(connection);
            requireCurrentSearch(generation);
            connection.setConnectTimeout(12000); connection.setReadTimeout(18000);
            connection.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/125 Mobile Safari/537.36");
            connection.connect();
            requireCurrentSearch(generation);
            try (InputStream input = connection.getInputStream()) {
                requireCurrentSearch(generation);
                return BitmapFactory.decodeStream(input);
            }
        } catch (Exception ignored) { return null; }
        finally {
            if (connection != null) {
                activeConnections.remove(connection);
                connection.disconnect();
            }
        }
    }

    private void downloadAndSend(String address) {
        final long generation = searchGeneration;
        status.setText("جارٍ تجهيز الصورة...");
        submitSearchTask(generation, () -> {
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(address).openConnection();
                activeConnections.add(connection);
                requireCurrentSearch(generation);
                connection.setConnectTimeout(15000); connection.setReadTimeout(25000);
                connection.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/125 Mobile Safari/537.36");
                connection.connect();
                File folder = new File(getCacheDir(), "images");
                if (!folder.exists() && !folder.mkdirs()) throw new Exception("تعذر إنشاء مجلد مؤقت");
                String type = connection.getContentType();
                String extension = type != null && type.contains("png") ? ".png" : ".jpg";
                File target = new File(folder, "nezzer-image-" + System.currentTimeMillis() + extension);
                try (InputStream input = connection.getInputStream(); FileOutputStream output = new FileOutputStream(target)) {
                    byte[] buffer = new byte[16384]; int count;
                    while ((count = input.read(buffer)) != -1) {
                    requireCurrentSearch(generation);
                    output.write(buffer, 0, count);
                }
                }
                Uri uri = FileProvider.getUriForFile(this, getPackageName() + ".provider", target);
                runOnUiThread(() -> {
                    if (isCurrentSearch(generation)) sendToNezzer(uri);
                });
            } catch (Exception e) {
                if (isCurrentSearch(generation)) runOnUiThread(() -> {
                    if (isCurrentSearch(generation)) status.setText("تعذر تنزيل الصورة: " + e.getMessage());
                });
            } finally {
                if (connection != null) {
                    activeConnections.remove(connection);
                    connection.disconnect();
                }
            }
        });
    }

    private void sendToNezzer(Uri uri) {
        Intent intent = new Intent(this, LensSearchActivity.class);
        intent.setAction(Intent.ACTION_SEND);
        intent.setType("image/*");
        intent.putExtra(Intent.EXTRA_STREAM, uri);
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        startActivity(intent);
        status.setText("تم إرسال الصورة إلى البحث.");
    }

    private void launchAllImagesInLens() {
        final long generation = searchGeneration;
        ArrayList<String> urls = new ArrayList<>(currentSearchImageUrls);
        ArrayList<File> localFiles = new ArrayList<>(currentSearchLocalImages);
        if (urls.isEmpty() && localFiles.isEmpty()) return;

        // Randomize extracted candidates before applying the ten-image upload cap.
        // This prevents Google Lens from always receiving only the first images.
        Collections.shuffle(urls);
        Collections.shuffle(localFiles);

        searchAllButton.setEnabled(false);
        status.setText("جارٍ تجهيز الصور للبحث...");
        submitSearchTask(generation, () -> {
            ArrayList<Uri> readyUris = new ArrayList<>();
            File shareDir = new File(getCacheDir(), "images");
            if (!shareDir.exists() && !shareDir.mkdirs()) {
                throw new IllegalStateException("تعذر إنشاء مجلد الصور المؤقت.");
            }
            int limit = 10;
            int index = 0;
            try {
                for (String address : urls) {
                    requireCurrentSearch(generation);
                    if (index >= limit) break;
                    HttpURLConnection connection = null;
                    try {
                        connection = (HttpURLConnection) new URL(address).openConnection();
                        activeConnections.add(connection);
                        connection.setConnectTimeout(15000);
                        connection.setReadTimeout(25000);
                        connection.setRequestProperty("User-Agent",
                            "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/125 Mobile Safari/537.36");
                        connection.connect();
                        requireCurrentSearch(generation);
                        String type = connection.getContentType();
                        String extension = type != null && type.toLowerCase(java.util.Locale.ROOT).contains("png")
                            ? ".png" : ".jpg";
                        File target = new File(shareDir, "lens-batch-" + generation + "-" + index + extension);
                        try (InputStream input = connection.getInputStream();
                             FileOutputStream output = new FileOutputStream(target)) {
                            byte[] buffer = new byte[16384];
                            int count;
                            while ((count = input.read(buffer)) != -1) {
                                requireCurrentSearch(generation);
                                output.write(buffer, 0, count);
                            }
                        }
                        readyUris.add(FileProvider.getUriForFile(
                            this, getPackageName() + ".provider", target));
                        index++;
                    } catch (Exception downloadError) {
                        if (connection != null) {
                            // Continue with the remaining images if one URL is unavailable.
                        }
                    } finally {
                        if (connection != null) {
                            activeConnections.remove(connection);
                            connection.disconnect();
                        }
                    }
                }
                for (File source : localFiles) {
                    requireCurrentSearch(generation);
                    if (index >= limit) break;
                    if (source == null || !source.isFile()) continue;
                    File target = new File(shareDir,
                        "lens-batch-" + generation + "-" + index + ".jpg");
                    if (!source.getCanonicalFile().equals(target.getCanonicalFile())) {
                        try (InputStream input = new FileInputStream(source);
                             FileOutputStream output = new FileOutputStream(target)) {
                            byte[] buffer = new byte[16384];
                            int count;
                            while ((count = input.read(buffer)) != -1) {
                                requireCurrentSearch(generation);
                                output.write(buffer, 0, count);
                            }
                        }
                    }
                    readyUris.add(FileProvider.getUriForFile(
                        this, getPackageName() + ".provider", target));
                    index++;
                }
                if (readyUris.isEmpty()) throw new IllegalStateException("لم نتمكن من تجهيز أي صورة.");
                ArrayList<Uri> finalUris = readyUris;
                runOnUiThread(() -> {
                    if (!isCurrentSearch(generation)) return;
                    Intent intent = new Intent(this, LensSearchActivity.class);
                    intent.setAction(Intent.ACTION_SEND_MULTIPLE);
                    intent.setType("image/*");
                    intent.putParcelableArrayListExtra(Intent.EXTRA_STREAM, finalUris);
                    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    startActivity(intent);
                    status.setText("تم إرسال " + finalUris.size() + " صورة إلى البحث.");
                    searchAllButton.setEnabled(true);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (isCurrentSearch(generation)) {
                        status.setText("تعذر تجهيز الصور: " + e.getMessage());
                        searchAllButton.setEnabled(true);
                    }
                });
            }
        });
    }

    @Override protected void onDestroy() {
        beginNewSearch();
        executor.shutdownNow();
        super.onDestroy();
    }
}