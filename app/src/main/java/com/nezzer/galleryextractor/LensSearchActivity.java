package com.nezzer.galleryextractor;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebChromeClient;
import android.webkit.ValueCallback;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.CookieManager;
import android.graphics.Typeface;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URI;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;

public class LensSearchActivity extends Activity {
    private static final int PICK_IMAGE = 41;
    private final ExecutorService worker = Executors.newCachedThreadPool();
    private final ExecutorService imageLoader = Executors.newFixedThreadPool(2);
    private TextView status;
    private TextView intro;
    private TextView searchTitle;
    private Button choose;
    private ProgressBar progress;
    private Uri selectedImage;
    private View mainView;
    private WebView productWebView;
    private WebView validatorWebView;
    private LinearLayout resultsRoot, galleryPanel, productPanel, galleryGrid, currentGalleryRow;
    private FrameLayout resultsOverlayRoot;
    private final Handler galleryRevealHandler = new Handler(Looper.getMainLooper());
    private Runnable galleryExpandRunnable;
    private TextView galleryStatus;
    private int galleryCardCount = 0;
    private boolean galleryDisplayed = false;
    private final Set<String> displayedProductKeys = new LinkedHashSet<>();
    private final Set<String> pendingProductKeys = new LinkedHashSet<>();
    private final ArrayList<Uri> batchImages = new ArrayList<>();
    private final ArrayList<LensJob> lensJobs = new ArrayList<>();
    // Twenty independent browser workers; each browser receives one image per wave.
    private static final int BROWSER_COUNT = 20;
    private static final int IMAGES_PER_BROWSER = 1;
    private static final int MAX_ACTIVE_LENS_RESULT_VIEWS = 20;
    private final int[] browserNextSequence = new int[BROWSER_COUNT];
    private int activeBrowserPair = 0;
    private int activePairPendingSearches = 0;
    private final ArrayList<LensJob> pendingLensResultPages = new ArrayList<>();
    // Keep all twenty result WebViews visible together.
    private static final int MAX_RETAINED_LENS_WINDOWS = 20;
    private final ArrayList<LensJob> retainedLensWindows = new ArrayList<>();
    private LinearLayout lensWindowsPanel, lensWindowsGrid, currentLensWindowRow;
    private TextView lensWindowsStatus;
    private int lensWindowCount = 0;
    private int batchImageIndex = 0;
    private int batchImagesPrepared = 0;
    private int batchGeneration = 0;
    private boolean batchSearchActive = false;
    private final Object googleCookieLock = new Object();
    // Card extraction runs in strict pairs of browser profiles: 0-1, 2-3, 4-5.
    private final Object cardWaveLock = new Object();
    private int activeCardWave = 0;
    // Immutable cookie snapshot captured from the one master Lens session.
    private String baseLensCookies = "";

    private final class LensJob {
        final Uri image;
        final int index;
        final int generation;
        WebView webView;
        boolean uploadStarted = false;
        boolean resultsLoaded = false;
        boolean pollingStarted = false;
        boolean finished = false;
        boolean resultNavigationStarted = false;
        boolean resultPageStarted = false;
        boolean resultTimeoutScheduled = false;
        boolean uploadResponseReceived = false;
        boolean resultQueued = false;
        boolean resultViewActive = false;
        String profileName;
        CookieManager profileCookies;
        BrowserSession browserSession;
        boolean sessionReleased = false;
        String resultPageUrl;
        String responseHtml;
        byte[] uploadImageBytes;
        LinearLayout windowCard;
        int pollCount = 0;
        int stableBottomPolls = 0;
        int lastHeight = -1;
        LensJob(Uri image, int index, int generation) {
            this.image = image; this.index = index; this.generation = generation;
        }
    }

    // A browser profile is shared by exactly two adjacent image jobs.
    private final class BrowserProductCard {
        final String localKey;
        final String globalKey;
        final String productUrl;
        final String imageUrl;
        Bitmap bitmap;
        BrowserProductCard(String localKey, String globalKey, String productUrl,
                           String imageUrl, Bitmap bitmap) {
            this.localKey = localKey;
            this.globalKey = globalKey;
            this.productUrl = productUrl;
            this.imageUrl = imageUrl;
            this.bitmap = bitmap;
        }
    }

    private final class BrowserSession {
        final String profileName;
        final int browserIndex;
        final int expectedJobs;
        final ExecutorService cardWorker = Executors.newSingleThreadExecutor();
        boolean cardWaveDrained = false;
        boolean cardTaskRunning = false;
        int pendingCardTasks = 0;
        final java.util.ArrayDeque<Runnable> waitingCardTasks = new java.util.ArrayDeque<>();
        final ArrayList<BrowserProductCard> products = new ArrayList<>();
        CookieManager cookies;
        boolean initialized = false;
        int releasedJobs = 0;
        boolean deleted = false;
        LinearLayout resultSection;
        LinearLayout resultGrid;
        LinearLayout currentRow;
        TextView resultStatus;
        int resultCardCount = 0;
        final Set<String> displayedKeys = new LinkedHashSet<>();
        final Set<String> pendingKeys = new LinkedHashSet<>();
        BrowserSession(String profileName, int browserIndex, int expectedJobs) {
            this.profileName = profileName;
            this.browserIndex = browserIndex;
            this.expectedJobs = expectedJobs;
        }
    }

    private ValueCallback<Uri[]> lensFileCallback;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(28, 36, 28, 24);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setBackgroundColor(0xFFF7F8FA);

        searchTitle = new TextView(this);
        searchTitle.setText("Nezzer Image Search");
        searchTitle.setTextSize(23);
        searchTitle.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        searchTitle.setTextColor(0xFF172033);
        root.addView(searchTitle);

        intro = new TextView(this);
        intro.setText("استقبل الصور المستخرجة وابحث عنها مباشرة باستخدام Google Lens.");
        intro.setTextSize(16);
        intro.setTextColor(0xFF465064);
        intro.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(-1, -2);
        ip.topMargin = 18;
        root.addView(intro, ip);

        choose = new Button(this);
        choose.setText("اختيار صور والبحث");
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(-1, -2);
        cp.topMargin = 28;
        root.addView(choose, cp);
        choose.setOnClickListener(v -> pickImage());

        progress = new ProgressBar(this);
        progress.setVisibility(View.GONE);
        LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams(-2, -2);
        pp.topMargin = 22;
        root.addView(progress, pp);

        status = new TextView(this);
        status.setText("اختر صورة منتج للبدء.");
        status.setTextSize(15);
        status.setTextColor(0xFF263247);
        status.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(-1, -2);
        sp.topMargin = 22;
        root.addView(status, sp);
        mainView = root;
        setContentView(root);

        // Warm up Google's Lens origin in a persistent WebView first.
        // WebView owns the durable cookie jar used by subsequent upload requests.
        lensSessionWebView = new WebView(this);
        lensSessionWebView.setAlpha(0.01f);
        lensSessionWebView.getSettings().setJavaScriptEnabled(true);
        lensSessionWebView.getSettings().setDomStorageEnabled(true);
        lensSessionWebView.getSettings().setUserAgentString(
                "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36");
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(lensSessionWebView, true);
        root.addView(lensSessionWebView, new LinearLayout.LayoutParams(1, 1));
        lensSessionWebView.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView view, String url) {
                // Google may redirect to another Google host; do not require
                // the final URL to remain exactly lens.google.com.
                if (url != null && url.toLowerCase(java.util.Locale.US).contains("google.com")) {
                    CookieManager.getInstance().flush();
                    // Per-batch warmup WebViews own their own completion callbacks.
                }
            }
        });
        // A fresh Lens session is created for every image search.
        lensSessionReady = false;
        // Session initialization is deferred until the user selects an image.
        consumeIncomingImages(getIntent());
    }

    private void consumeIncomingImages(Intent intent) {
        if (intent == null) return;
        ArrayList<Uri> chosen = new ArrayList<>();
        android.content.ClipData clip = intent.getClipData();
        if (clip != null) {
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null && !chosen.contains(uri)) chosen.add(uri);
            }
        }
        String action = intent.getAction();
        if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> streams = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (streams != null) for (Uri uri : streams) {
                if (uri != null && !chosen.contains(uri)) chosen.add(uri);
            }
        } else if (Intent.ACTION_SEND.equals(action)) {
            Uri stream = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (stream != null && !chosen.contains(stream)) chosen.add(stream);
        }
        if (chosen.isEmpty() && intent.getData() != null) chosen.add(intent.getData());
        if (!chosen.isEmpty()) {
            int flags = intent.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION;
            for (Uri uri : chosen) {
                try { getContentResolver().takePersistableUriPermission(uri, flags); }
                catch (Exception ignored) { }
            }
            search(chosen);
        }
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        consumeIncomingImages(intent);
    }

    private void pickImage() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.setType("image/*");
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(i, PICK_IMAGE);
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == PICK_IMAGE && resultCode == RESULT_OK && data != null) {
            ArrayList<Uri> chosen = new ArrayList<>();
            if (data.getClipData() != null) {
                android.content.ClipData clip = data.getClipData();
                for (int i = 0; i < clip.getItemCount(); i++) {
                    Uri uri = clip.getItemAt(i).getUri();
                    if (uri != null && !chosen.contains(uri)) chosen.add(uri);
                }
            } else if (data.getData() != null) {
                chosen.add(data.getData());
            }
            if (!chosen.isEmpty()) {
                int flags = data.getFlags() & (Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                for (Uri uri : chosen) {
                    try { getContentResolver().takePersistableUriPermission(uri, flags & Intent.FLAG_GRANT_READ_URI_PERMISSION); }
                    catch (Exception ignored) { }
                }
                search(chosen);
            }
        }
    }

    private WebView backgroundLensView;
    private WebView lensSessionWebView;
    private Uri pendingSearchImage;
    private boolean lensSessionReady = false;
    private boolean lensWarmupInProgress = false;
    private boolean batchWarmupStarted = false;
    private boolean batchWarmupComplete = false;
    private boolean batchCookiesCleared = false;
    private int batchWarmupGeneration = -1;
    private int batchWarmupStartIndex = -1;
    private int batchWarmupEndIndex = -1;
    private WebView batchWarmupView;
    private int activeBatchPendingUploads = 0;
    private int pendingNextBatchIndex = -1;
    private long pendingNextBatchAt = 0L;
    private int pendingNextBatchGeneration = -1;
    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private int lensPollCount = 0;
    private int stableBottomPolls = 0;
    private int lastLensHeight = -1;
    private boolean lensAutoFinishStarted = false;
    private final Set<String> collectedLensLinks = new LinkedHashSet<>();

    private void search(Uri image) {
        ArrayList<Uri> one = new ArrayList<>();
        one.add(image);
        search(one);
    }

    private void search(List<Uri> images) {
        if (images == null || images.isEmpty()) return;

        // Invalidate old work and stop each old browser collector independently.
        batchSearchActive = false;
        batchGeneration++;
        for (BrowserSession oldSession : browserSessions) {
            if (oldSession != null) oldSession.cardWorker.shutdownNow();
        }
        for (LensJob oldJob : new ArrayList<>(lensJobs)) {
            releaseLensJobSession(oldJob);
            oldJob.finished = true;
        }
        lensJobs.clear();
        pendingLensResultPages.clear();
        if (lensSessionWebView != null) lensSessionWebView.stopLoading();

        batchImages.clear();
        for (Uri uri : images) if (uri != null && !batchImages.contains(uri)) batchImages.add(uri);
        if (batchImages.size() > 10) {
            // Select a random sample of ten distinct images; never upload more than ten.
            Collections.shuffle(batchImages);
            while (batchImages.size() > 10) batchImages.remove(batchImages.size() - 1);
        }
        if (batchImages.isEmpty()) return;

        batchImageIndex = 0;
        batchImagesPrepared = 0;
        synchronized (cardWaveLock) { activeCardWave = 0; }
        for (int i = 0; i < BROWSER_COUNT; i++) browserNextSequence[i] = 0;
        activeBrowserPair = 0;
        activePairPendingSearches = 0;
        batchSearchActive = true;
        batchWarmupStarted = false;
        batchWarmupComplete = false;
        choose.setEnabled(false);
        progress.setVisibility(View.VISIBLE);
        collectedLensLinks.clear();
        displayedProductKeys.clear();
        pendingProductKeys.clear();
        status.setText("جارٍ تجهيز جلسة البحث...");
        for (int i = 0; i < BROWSER_COUNT; i++) {
            int jobsForBrowser = 0;
            for (int firstImage = i * IMAGES_PER_BROWSER;
                    firstImage < batchImages.size();
                    firstImage += BROWSER_COUNT * IMAGES_PER_BROWSER) {
                jobsForBrowser += Math.min(IMAGES_PER_BROWSER,
                        batchImages.size() - firstImage);
            }
            browserSessions[i] = jobsForBrowser == 0 ? null
                    : new BrowserSession("lens_g" + batchGeneration + "_b" + (i + 1),
                            i, jobsForBrowser);
        }
        createProductGallery(0);
        if (resultsRoot == null) { finishBatchSearch(); return; }

        final int generation = batchGeneration;
        for (int i = 0; i < batchImages.size(); i++) {
            LensJob job = new LensJob(batchImages.get(i), i, generation);
            lensJobs.add(job);
        }
        // At most ten distinct images are queued; when more were selected,
        // search() has already chosen a random sample of ten.
        prepareBatchImages(generation);
    }

    private void prepareBatchImages(int generation) {
        for (LensJob job : lensJobs) {
            worker.execute(() -> {
                byte[] prepared = null;
                String error = null;
                try {
                    prepared = makeUploadImage(job.image);
                } catch (Exception e) {
                    error = safeMessage(e);
                }
                final byte[] bytes = prepared;
                final String preparationError = error;
                runOnUiThread(() -> {
                    if (!isCurrentJob(job)) return;
                    if (bytes != null) job.uploadImageBytes = bytes;
                    else finishLensJob(job, "تعذر تجهيز الصورة: " + preparationError);
                    batchImagesPrepared++;
                    if (batchImagesPrepared >= lensJobs.size()) {
                        // Warm Lens only after every selected image has been prepared.
                        beginBatchLensWarmup(generation);
                    }
                });
            });
        }
    }

    // Prepare every image locally, then create one Google Lens session.
    // Uploads are strictly sequential: the next image starts as soon as the
    // previous HTTP upload response returns. The cookie jar is kept throughout.
    private void beginBatchLensWarmup(int generation) {
        if (!batchSearchActive || generation != batchGeneration) return;
        batchWarmupStarted = true;
        batchWarmupComplete = false;
        batchCookiesCleared = false;
        batchWarmupGeneration = generation;
        final long warmupStartedAt = System.currentTimeMillis();

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.removeAllCookies(removed -> {
            if (!batchSearchActive || generation != batchGeneration
                    || generation != batchWarmupGeneration) return;
            cookies.flush();
            batchCookiesCleared = true;

            WebView warmup = new WebView(this);
            batchWarmupView = warmup;
            warmup.setVisibility(View.INVISIBLE);
            warmup.setAlpha(0f);
            warmup.getSettings().setJavaScriptEnabled(true);
            warmup.getSettings().setDomStorageEnabled(true);
            cookies.setAcceptThirdPartyCookies(warmup, true);
            if (resultsRoot != null)
                resultsRoot.addView(warmup, new LinearLayout.LayoutParams(1, 1));
            warmup.setWebViewClient(new WebViewClient() {
                private boolean completed = false;
                @Override public void onPageFinished(WebView view, String url) {
                    if (!completed && url != null
                            && url.toLowerCase(java.util.Locale.US).contains("google.com")) {
                        completed = true;
                        completeBatchLensWarmup(generation, warmup);
                    }
                }
            });
            warmup.loadUrl("https://lens.google.com/");
            uiHandler.postDelayed(() -> completeBatchLensWarmup(generation, warmup), 5000);
        });
    }

    private void completeBatchLensWarmup(int generation, WebView warmup) {
        if (!batchSearchActive || generation != batchGeneration
                || generation != batchWarmupGeneration
                || !batchCookiesCleared || batchWarmupComplete) return;

        batchWarmupComplete = true;
        batchWarmupStarted = false;
        CookieManager.getInstance().flush();
        baseLensCookies = CookieManager.getInstance().getCookie("https://lens.google.com");
        if (baseLensCookies == null) baseLensCookies = "";
        if (warmup != null) {
            warmup.stopLoading();
            if (warmup.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup) warmup.getParent()).removeView(warmup);
            warmup.destroy();
        }
        if (batchWarmupView == warmup) batchWarmupView = null;
        batchImageIndex = 0;
        status.setText("جارٍ إرسال الصور واحدة تلو الأخرى...");
        startNextLensUpload(generation);
    }

    // Launch all twenty browser workers together. Each worker takes exactly one image
    // in the current wave; the next wave starts only after all uploads in this wave
    // have returned. Card collection remains independent and continues in parallel.
    private void startNextLensUpload(int generation) {
        if (!batchSearchActive || generation != batchGeneration || !batchWarmupComplete) return;
        startActiveBrowserPair(generation);
    }

    private void startActiveBrowserPair(int generation) {
        if (!batchSearchActive || generation != batchGeneration) return;
        activePairPendingSearches = 0;
        for (int browser = 0; browser < BROWSER_COUNT; browser++)
            startNextLensUploadForBrowser(browser, generation);
        if (activePairPendingSearches == 0) {
            activeBrowserPair++;
            boolean hasNextWave = false;
            for (int browser = 0; browser < BROWSER_COUNT; browser++) {
                if (activeBrowserPair * BROWSER_COUNT + browser < lensJobs.size()) {
                    hasNextWave = true;
                    break;
                }
            }
            if (hasNextWave) startActiveBrowserPair(generation);
            else maybeFinishBatchSearch();
        }
    }

    private void startNextLensUploadForBrowser(int browser, int generation) {
        if (!batchSearchActive || generation != batchGeneration || !batchWarmupComplete
                || browser < 0 || browser >= BROWSER_COUNT) return;
        int sequence = browserNextSequence[browser];
        if (sequence != activeBrowserPair) return;
        int index = activeBrowserPair * BROWSER_COUNT + browser;
        if (index >= lensJobs.size()) return;
        browserNextSequence[browser]++;
        LensJob job = lensJobs.get(index);
        if (job.finished || job.uploadImageBytes == null) return;
        job.uploadStarted = true;
        activePairPendingSearches++;
        prepareLensJobSession(job, () -> startLensUpload(job));
    }

    private void markLensUploadResponseFinished(LensJob job) {
        if (job == null || job.uploadResponseReceived) return;
        job.uploadResponseReceived = true;
        if (job.generation == batchGeneration && activePairPendingSearches > 0)
            activePairPendingSearches--;
        if (job.generation == batchGeneration && activePairPendingSearches == 0) {
            activeBrowserPair++;
            startActiveBrowserPair(job.generation);
        }
    }

    private boolean allBrowserJobsDispatched() {
        for (int browser = 0; browser < BROWSER_COUNT; browser++) {
            int nextIndex = browserNextSequence[browser] * BROWSER_COUNT + browser;
            if (nextIndex < lensJobs.size()) return false;
        }
        return true;
    }

    private boolean allBrowserCardTasksDrained() {
        for (BrowserSession session : browserSessions) {
            if (session == null) continue;
            synchronized (session) {
                if (session.pendingCardTasks != 0 || session.cardTaskRunning
                        || !session.waitingCardTasks.isEmpty()) return false;
            }
        }
        return true;
    }

    private void maybeFinishBatchSearch() {
        if (!batchSearchActive || !allBrowserJobsDispatched()) return;
        for (LensJob job : lensJobs) if (!job.finished) return;
        if (!allBrowserCardTasksDrained()) return;
        finishBatchSearch();
    }

    // Card extraction is independent of the twenty-browser upload waves. Cards
    // already found keep downloading while all browser workers continue searching.
    private void dispatchBrowserCardTasks(BrowserSession session, int generation) {
        if (session == null || !batchSearchActive || generation != batchGeneration) return;
        Runnable next;
        synchronized (session) {
            if (session.cardTaskRunning || session.waitingCardTasks.isEmpty()) return;
            next = session.waitingCardTasks.pollFirst();
            if (next == null) return;
            session.cardTaskRunning = true;
        }
        try {
            session.cardWorker.execute(next);
        } catch (java.util.concurrent.RejectedExecutionException ignored) {
            synchronized (session) {
                session.cardTaskRunning = false;
                session.pendingCardTasks = Math.max(0, session.pendingCardTasks - 1);
            }
            scheduleCardWaveDrain(generation);
        }
    }

    private void scheduleCardWaveDrain(int generation) {
        if (!batchSearchActive || generation != batchGeneration) return;
        for (BrowserSession session : browserSessions)
            dispatchBrowserCardTasks(session, generation);
        maybeFinishBatchSearch();
    }

    private void advanceCardWaveIfReady(int generation) {
        // Kept for existing callbacks. Search scheduling never waits for card collection.
        scheduleCardWaveDrain(generation);
    }

    private void failBatchLensWarmup(int generation, String message) {
        if (generation != batchGeneration || !batchSearchActive) return;
        batchSearchActive = false;
        batchWarmupStarted = false;
        batchWarmupComplete = false;
        if (batchWarmupView != null) {
            batchWarmupView.stopLoading();
            if (batchWarmupView.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup) batchWarmupView.getParent()).removeView(batchWarmupView);
            batchWarmupView.destroy();
            batchWarmupView = null;
        }
        for (LensJob job : new ArrayList<>(lensJobs)) {
            releaseLensJobSession(job);
            job.finished = true;
        }
        progress.setVisibility(View.GONE);
        choose.setEnabled(true);
        status.setText(message);
    }

    // Each selected image owns an independent, hidden WebView.
    // All extracted product cards are added to the original shared full-screen gallery.
    private void createHiddenLensSession(LensJob job) {
        WebView web = job.webView;
        if (web == null || job.profileCookies == null) {
            finishLensJob(job, "جلسة نتائج الصورة غير جاهزة");
            return;
        }
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setUserAgentString("Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36");
        CookieManager cookies = job.profileCookies;
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, true);
        web.addJavascriptInterface(new LensBridge(job), "LensResults");
        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, Bitmap favicon) {
                if (!isCurrentJob(job)) return;
                // Only the upload-result navigation is eligible for extraction.
                if (job.resultNavigationStarted) job.resultPageStarted = true;
            }

            @Override public void onPageFinished(WebView view, String url) {
                if (!isCurrentJob(job) || !job.uploadStarted || !job.resultsLoaded
                        || !job.resultNavigationStarted || !job.resultPageStarted
                        || job.pollingStarted) return;
                job.pollingStarted = true;
                if (!job.resultTimeoutScheduled) {
                    job.resultTimeoutScheduled = true;
                    uiHandler.postDelayed(() -> {
                        if (isCurrentJob(job)) finishLensJob(job, null);
                    }, 60000);
                }
                pollLensDom(job);
            }

            @Override public void onReceivedError(WebView view, android.webkit.WebResourceRequest request,
                    android.webkit.WebResourceError error) {
                if (request.isForMainFrame() && job.resultNavigationStarted && isCurrentJob(job))
                    finishLensJob(job, "تعذر تحميل صفحة نتائج Lens");
            }

            @Override public void onReceivedHttpError(WebView view, android.webkit.WebResourceRequest request,
                    android.webkit.WebResourceResponse response) {
                if (request.isForMainFrame() && job.resultNavigationStarted
                        && response.getStatusCode() >= 400 && isCurrentJob(job))
                    finishLensJob(job, "صفحة نتائج Lens أعادت HTTP " + response.getStatusCode());
            }
        });
        // The per-image window is created as soon as its isolated profile exists,
        // not after Google's upload response. This makes every selected image visible
        // in the monitor while uploads continue sequentially.
        if (job.windowCard == null) attachVisibleLensWindow(job, web);
        job.resultViewActive = true;
        // Open the result URL returned for this image directly. Its upload has
        // already been acknowledged and its cookies stored before this point.
        job.resultNavigationStarted = true;
        // Restore the previously used Google navigation path. Rendering the raw
        // upload response exposed Google's verification page in every result tile.
        web.loadUrl(job.resultPageUrl);
        uiHandler.postDelayed(() -> {
            if (isCurrentJob(job) && !job.pollingStarted)
                finishLensJob(job, "انتهت مهلة فتح نتائج Lens");
        }, 60000);
    }

    private void attachVisibleLensWindow(LensJob job, WebView web) {
        if (lensWindowsGrid == null || job == null || web == null) return;
        if (currentLensWindowRow == null || (lensWindowCount % 2) == 0) {
            currentLensWindowRow = new LinearLayout(this);
            currentLensWindowRow.setOrientation(LinearLayout.HORIZONTAL);
            lensWindowsGrid.addView(currentLensWindowRow,
                    new LinearLayout.LayoutParams(-1, -2));
        }
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(4), dp(4), dp(4), dp(4));
        android.graphics.drawable.GradientDrawable bg =
                new android.graphics.drawable.GradientDrawable();
        bg.setColor(0xFFFFFFFF);
        bg.setCornerRadius(dp(8));
        bg.setStroke(dp(1), 0xFFD5DAE3);
        card.setBackground(bg);
        LinearLayout.LayoutParams cardParams = new LinearLayout.LayoutParams(0, -2, 1f);
        cardParams.setMargins(dp(2), dp(3), dp(2), dp(3));
        web.setVisibility(View.VISIBLE);
        web.setAlpha(1f);
        // The browser window uses the space previously occupied by its status label.
        card.addView(web, new LinearLayout.LayoutParams(-1, dp(150)));
        // Keep all twenty real result pages attached; evict only if the limit is exceeded.
        while (retainedLensWindows.size() >= MAX_RETAINED_LENS_WINDOWS) {
            LensJob evict = null;
            for (LensJob candidate : retainedLensWindows) {
                if (candidate.finished) { evict = candidate; break; }
            }
            if (evict == null) break;
            retainedLensWindows.remove(evict);
            if (evict.windowCard != null && evict.windowCard.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup) evict.windowCard.getParent()).removeView(evict.windowCard);
            releaseLensJobSession(evict);
        }
        currentLensWindowRow.addView(card, cardParams);
        retainedLensWindows.add(job);
        job.windowCard = card;
        lensWindowCount++;
        updateLensWindowStatus();
    }

    private void updateLensWindowStatus() {
        if (lensWindowsStatus == null) return;
        int created = 0, active = 0, queued = 0, finished = 0;
        for (LensJob item : lensJobs) {
            if (item.webView != null || item.windowCard != null) created++;
            if (item.resultViewActive) active++;
            if (item.resultQueued) queued++;
            if (item.finished) finished++;
        }
        lensWindowsStatus.setText("الصور: " + lensJobs.size()
                + " | نوافذ أُنشئت: " + created
                + " | مفتوحة: " + active
                + " | بالانتظار: " + queued
                + " | مكتملة: " + finished);
    }

    private void openPendingLensResultPages() {
        if (!batchSearchActive) return;
        int active = 0;
        for (LensJob job : lensJobs)
            if (!job.finished && job.resultViewActive) active++;
        while (active < MAX_ACTIVE_LENS_RESULT_VIEWS && !pendingLensResultPages.isEmpty()) {
            LensJob next = pendingLensResultPages.remove(0);
            next.resultQueued = false;
            if (!isCurrentJob(next) || next.finished || next.resultPageUrl == null
                    || next.resultPageUrl.isEmpty()) continue;
            createHiddenLensSession(next);
            if (next.resultViewActive) active++;
        }
    }

    private boolean isCurrentJob(LensJob job) {
        return batchSearchActive && job != null && !job.finished
                && job.generation == batchGeneration && lensJobs.contains(job);
    }

    private void destroyLensJobWebViewOnly(LensJob job) {
        if (job == null) return;
        if (job.webView != null) {
            WebView view = job.webView;
            view.stopLoading();
            if (view.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup) view.getParent()).removeView(view);
            view.destroy();
            job.webView = null;
        }
        job.resultViewActive = false;
    }

    private void releaseLensJobSession(LensJob job) {
        if (job == null) return;
        retainedLensWindows.remove(job);
        destroyLensJobWebViewOnly(job);
        BrowserSession session = job.browserSession;
        if (session == null && (job.index % IMAGES_PER_BROWSER) == 1 && job.index > 0
                && job.index - 1 < lensJobs.size())
            session = lensJobs.get(job.index - 1).browserSession;
        job.profileCookies = null;
        if (session != null && !job.sessionReleased) {
            job.sessionReleased = true;
            session.releasedJobs++;
            // Keep this browser's card worker alive until its own queued cards
            // have all been built and delivered to the shared gallery.
            maybeReleaseBrowserCardWorker(session);
        }
        job.browserSession = session;
        job.profileName = null;
    }

    private void finishLensJob(LensJob job, String error) {
        if (job == null || job.finished) return;
        // Stop this Lens page after its collection window; already-added gallery
        // cards remain untouched and other image jobs continue independently.
        if (job.resultQueued) {
            pendingLensResultPages.remove(job);
            job.resultQueued = false;
        }
        // Keep this completed result WebView attached so the user can inspect it.
        // It no longer counts against active concurrency; the oldest completed
        // window is evicted only when a ninth result page needs a display slot.
        job.resultViewActive = false;
        job.finished = true;
        scheduleCardWaveDrain(job.generation);
        updateLensWindowStatus();
        openPendingLensResultPages();
        if (error != null && galleryStatus != null)
            galleryStatus.setText("انتهى بحث " + (job.index + 1) + " مع تعذر جزئي: " + error);
        int finished = 0;
        for (LensJob item : lensJobs) if (item.finished) finished++;
        if (galleryStatus != null && finished < lensJobs.size())
            galleryStatus.setText("اكتمل " + finished + " من " + lensJobs.size() + " بحث — النتائج: " + galleryCardCount);
        // Finish only after all twenty browser workers have dispatched every image.
        maybeFinishBatchSearch();
    }

    private void finishBatchSearch() {
        if (!batchSearchActive) return;
        batchSearchActive = false;
        pendingSearchImage = null;
        lensWarmupInProgress = false;
        batchWarmupStarted = false;
        batchWarmupComplete = false;
        batchCookiesCleared = false;
        pendingLensResultPages.clear();
        lensAutoFinishStarted = true;
        progress.setVisibility(View.GONE);
        choose.setEnabled(true);
        revealProductGallery();
        if (galleryStatus != null)
            galleryStatus.setText("اكتمل البحث في " + batchImages.size() + " صورة — النتائج: " + galleryCardCount);
        status.setText("اكتمل البحث في جميع الصور.");
    }

    private void failLensSessionWarmup(String message) {
        if (pendingSearchImage == null || lensSessionReady) return;
        pendingSearchImage = null;
        lensWarmupInProgress = false;
        showUploadFailure(message);
    }

    private void showUploadFailure(String message) {
        progress.setVisibility(View.GONE);
        choose.setEnabled(true);
        status.setText(message);
    }

    // Each visible Lens window is a separate WebView, while cookies are kept
    // in Android's standard shared CookieManager. Avoid experimental multi-profile
    // WebView APIs, which are unavailable or unstable on many Android System WebView builds.
    private void prepareLensJobSession(LensJob job, Runnable ready) {
        if (!isCurrentJob(job)) return;
        try {
            int browserIndex = (job.index / IMAGES_PER_BROWSER) % BROWSER_COUNT;
            BrowserSession session = browserSessions[browserIndex];
            if (session == null || session.deleted) {
                finishLensJob(job, "جلسة المتصفح غير متاحة");
                markLensUploadResponseFinished(job);
                return;
            }

            job.browserSession = session;
            CookieManager cookies = CookieManager.getInstance();
            cookies.setAcceptCookie(true);
            session.cookies = cookies;
            job.profileCookies = cookies;

            WebView web = new WebView(this);
            job.webView = web;
            cookies.setAcceptThirdPartyCookies(web, true);
            attachVisibleLensWindow(job, web);
            ready.run();
        } catch (Exception e) {
            finishLensJob(job, "تعذر تجهيز نافذة المتصفح: " + safeMessage(e));
            markLensUploadResponseFinished(job);
        }
    }

    private void startLensUpload(LensJob job) {
        if (job.profileCookies == null) {
            finishLensJob(job, "جلسة الصورة غير جاهزة");
            markLensUploadResponseFinished(job);
            return;
        }
        job.profileCookies.flush();
        worker.execute(() -> {
            try {
                SearchResult result = googleLensSearch(job.uploadImageBytes, job.profileCookies);
                // Release the prepared JPEG as soon as this browser's upload completes.
                job.uploadImageBytes = null;
                runOnUiThread(() -> {
                    markLensUploadResponseFinished(job);
                    if (!isCurrentJob(job)) return;
                    collectedLensLinks.addAll(result.aliexpressUrls);
                    job.resultsLoaded = true;
                    job.resultPageUrl = result.resultsPage;
                    // The response HTML is not needed after extracting the result URL.
                    job.responseHtml = null;
                    if (result.resultsPage != null && !result.resultsPage.isEmpty()) {
                        // The HTTP upload is complete; queue its independent result page.
                        // The next image upload is already allowed to start, while no more
                        // than MAX_ACTIVE_LENS_RESULT_VIEWS result WebViews remain active.
                        if (!job.resultQueued) {
                            job.resultQueued = true;
                            pendingLensResultPages.add(job);
                        }
                        updateLensWindowStatus();
                        openPendingLensResultPages();
                    } else {
                        finishLensJob(job, "لم يُرجع Google رابط نتائج صالحًا");
                    }
                });
            } catch (Exception e) {
                job.uploadImageBytes = null;
                String error = safeMessage(e);
                runOnUiThread(() -> {
                    markLensUploadResponseFinished(job);
                    finishLensJob(job, error);
                });
            }
        });
    }

    private final class LensBridge {
        private final LensJob job;
        LensBridge(LensJob job) { this.job = job; }
        @JavascriptInterface
        public void onLinks(String json) {
            runOnUiThread(() -> {
                if (!isCurrentJob(job)) return;
                try {
                    JSONArray array = new JSONArray(json);
                    for (int i = 0; i < array.length(); i++) {
                        org.json.JSONObject item = array.optJSONObject(i);
                        if (item == null) continue;
                        String rawUrl = item.optString("href", "");
                        String imageUrl = item.optString("image", "");
                        SearchResult parsed = new SearchResult();
                        addGoogleResult(parsed, rawUrl);
                        for (String productUrl : parsed.aliexpressUrls) {
                            if (imageUrl.isEmpty()) continue;
                            collectedLensLinks.add(productUrl);
                            queueLensProductCard(job, productUrl, imageUrl);
                        }
                    }
                    updateGalleryStatusCounter();
                } catch (Exception ignored) { }
            });
        }
    }

        // Show Google's actual result page inside the app so the user can inspect
    // every visual result while we collect product links in parallel.
    private void loadLensResultsInBackground(String resultUrl) { }

        // Automatically scroll the Lens result document and harvest each newly
    // loaded batch. The user only chooses the image; no manual scrolling/tap.
    private void pollLensDom(LensJob job) {
        if (!isCurrentJob(job) || job.webView == null) return;
        WebView activeView = job.webView;
        // Keep collecting while the user browses the independent gallery.
        job.pollCount++;
        String script = "(function(){"
                + "var out=[];var seen=new Set();"
                + "function imgFor(a){var n=a;for(var k=0;k<6&&n;k++,n=n.parentElement){"
                + "var imgs=n.querySelectorAll?n.querySelectorAll('img'):[];"
                + "for(var j=0;j<imgs.length;j++){var im=imgs[j],r=im.getBoundingClientRect();"
                + "var u=im.currentSrc||im.src||im.getAttribute('data-src')||im.getAttribute('data-lazy-src')||'';"
                + "if(u&&r.width>=65&&r.height>=65&&im.naturalWidth>=65)return u;}}return '';}"
                + "document.querySelectorAll('a[href]').forEach(function(a){var h=a.href||a.getAttribute('href')||'';"
                + "if(!h||seen.has(h))return;seen.add(h);var im=imgFor(a);"
                + "if(!im){var p=a.parentElement;if(p){var x=p.querySelector('img');if(x)im=x.currentSrc||x.src||'';}}"
                + "out.push({href:h,image:im});});"
                + "var el=document.scrollingElement||document.documentElement;"
                + "var step=Math.max(450,Math.floor(window.innerHeight*0.8));"
                + "el.scrollTop=Math.min(el.scrollTop+step,Math.max(0,el.scrollHeight-el.clientHeight));"
                + "if(window.LensResults)window.LensResults.onLinks(JSON.stringify(out));"
                + "return JSON.stringify({height:el.scrollHeight,top:el.scrollTop,client:el.clientHeight});"
                + "})()";
        activeView.evaluateJavascript(script, value -> {
            if (!isCurrentJob(job) || job.webView != activeView) return;
            try {
                String json = value == null ? "{}" : value;
                if (json.length() >= 2 && json.startsWith("\"") && json.endsWith("\""))
                    json = json.substring(1, json.length()-1).replace("\\\"","\"").replace("\\\\","\\");
                org.json.JSONObject state = new org.json.JSONObject(json);
                int height=state.optInt("height",0), top=state.optInt("top",0), client=state.optInt("client",0);
                if(height==job.lastHeight && top+client>=height-12) job.stableBottomPolls++; else job.stableBottomPolls=0;
                job.lastHeight=height;
            } catch(Exception ignored) { }
            if(galleryStatus!=null) updateGalleryStatusCounter();
            if(job.stableBottomPolls>=10) {
                // Match the proven collector: Lens may append more products after
                // a pause at the bottom, so keep polling until the 60-second
                // collection timeout instead of closing this result page early.
                uiHandler.postDelayed(() -> pollLensDom(job),5000);
            } else {
                uiHandler.postDelayed(() -> pollLensDom(job),1200);
            }
        });
    }

        private void autoFinishLensResults() {
        // Results are streamed into the gallery; never stop at the first URL.
    }

    private void updateGalleryStatusCounter() {
        if (galleryStatus != null) {
            int total = displayedProductKeys.size();
            galleryCardCount = total;
            galleryStatus.setText("Total results: " + total
                    + " - Searches: " + lensJobs.size());
            galleryStatus.setTextDirection(View.TEXT_DIRECTION_LTR);
            galleryStatus.setGravity(Gravity.START);
        }
    }

    private void finishLensResults() {
        if (galleryStatus != null) updateGalleryStatusCounter();
    }

        private int dp(int value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private final BrowserSession[] browserSessions = new BrowserSession[BROWSER_COUNT];

    private void createProductGallery(int total) {
        galleryCardCount = 0;
        galleryDisplayed = false;
        currentGalleryRow = null;
        resultsRoot = new LinearLayout(this);
        resultsRoot.setOrientation(LinearLayout.VERTICAL);
        resultsRoot.setBackgroundColor(0xFFF5F6F8);
        galleryPanel = new LinearLayout(this);
        galleryPanel.setOrientation(LinearLayout.VERTICAL);
        galleryPanel.setVisibility(View.GONE);
        galleryPanel.setBackgroundColor(0xFFF5F6F8);
        galleryPanel.setPadding(dp(18), dp(24), dp(18), dp(12));
        TextView heading = new TextView(this);
        heading.setText("Product Results");
        heading.setTextSize(23);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        heading.setTextColor(0xFF1C263A);
        heading.setTextDirection(View.TEXT_DIRECTION_LTR);
        heading.setGravity(Gravity.START);
        galleryPanel.addView(heading, new LinearLayout.LayoutParams(-1,-2));
        galleryStatus = new TextView(this);
        updateGalleryStatusCounter();
        galleryStatus.setTextSize(14);
        galleryStatus.setTextColor(Color.DKGRAY);
        galleryStatus.setTextDirection(View.TEXT_DIRECTION_LTR);
        galleryStatus.setGravity(Gravity.START);
        galleryStatus.setPadding(0,dp(7),0,dp(16));
        galleryPanel.addView(galleryStatus,new LinearLayout.LayoutParams(-1,-2));
        ScrollView scroll=new ScrollView(this);
        galleryGrid=new LinearLayout(this);
        galleryGrid.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(galleryGrid,new ScrollView.LayoutParams(-1,-2));
        galleryPanel.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));

        // Keep the search title and independent Lens windows in the background.
        intro.setVisibility(View.GONE);
        choose.setVisibility(View.GONE);
        progress.setVisibility(View.GONE);
        status.setVisibility(View.GONE);
        resultsRoot.setPadding(dp(8), 0, dp(8), dp(2));

        lensWindowsPanel = new LinearLayout(this);
        lensWindowsPanel.setOrientation(LinearLayout.VERTICAL);
        lensWindowsPanel.setPadding(dp(5), dp(4), dp(5), dp(4));
        lensWindowsStatus = null;
        ScrollView lensWindowsScroll = new ScrollView(this);
        lensWindowsGrid = new LinearLayout(this);
        lensWindowsGrid.setOrientation(LinearLayout.VERTICAL);
        lensWindowsScroll.addView(lensWindowsGrid, new ScrollView.LayoutParams(-1, -2));
        lensWindowsPanel.addView(lensWindowsScroll, new LinearLayout.LayoutParams(-1, 0, 1));
        currentLensWindowRow = null;
        lensWindowCount = 0;

        Button newSearch=new Button(this);
        newSearch.setText("البحث عن صورة أخرى");
        newSearch.setOnClickListener(v->{
            batchSearchActive = false;
            batchImages.clear();
            for (LensJob job : new ArrayList<>(lensJobs)) {
                releaseLensJobSession(job);
                job.finished = true;
            }
            lensJobs.clear();
            pendingSearchImage = null;
            batchGeneration++;
            lensAutoFinishStarted=true;
            if(backgroundLensView!=null){backgroundLensView.stopLoading();backgroundLensView.destroy();backgroundLensView=null;}
            mainView.setVisibility(View.VISIBLE);
            if (mainView.getParent() instanceof android.view.ViewGroup) {
                ((android.view.ViewGroup) mainView.getParent()).removeView(mainView);
            }
            setContentView(mainView);
        });
        galleryPanel.addView(newSearch,new LinearLayout.LayoutParams(-1,-2));

        productPanel=new LinearLayout(this);
        productPanel.setOrientation(LinearLayout.VERTICAL);
        productPanel.setVisibility(View.GONE);
        productPanel.setBackgroundColor(0xFFFFFFFF);
        Button backToGallery=new Button(this);
        backToGallery.setText("العودة إلى صور النتائج");
        backToGallery.setOnClickListener(v->{
            if(productWebView!=null){productPanel.removeView(productWebView);productWebView.destroy();productWebView=null;}
            productPanel.setVisibility(View.GONE);
            galleryPanel.setVisibility(View.VISIBLE);
        });
        productPanel.addView(backToGallery,new LinearLayout.LayoutParams(-1,-2));

        if (mainView.getParent() instanceof android.view.ViewGroup) {
            ((android.view.ViewGroup) mainView.getParent()).removeView(mainView);
        }
        ((LinearLayout) mainView).setGravity(Gravity.TOP | Gravity.START);
        mainView.setPadding(dp(18), dp(24), dp(18), 0);
        resultsRoot.addView(mainView,new LinearLayout.LayoutParams(-1,dp(56)));
        resultsRoot.addView(lensWindowsPanel,new LinearLayout.LayoutParams(-1,0,1));

        // Overlay the product gallery above the search screen. Its top edge
        // rises smoothly from the bottom after the requested five-second pause.
        resultsOverlayRoot = new FrameLayout(this);
        resultsOverlayRoot.setBackgroundColor(0xFFF5F6F8);
        resultsOverlayRoot.addView(resultsRoot, new FrameLayout.LayoutParams(-1,-1));
        resultsOverlayRoot.addView(galleryPanel,
                new FrameLayout.LayoutParams(-1,dp(1),Gravity.BOTTOM));
        resultsOverlayRoot.addView(productPanel,
                new FrameLayout.LayoutParams(-1,-1,Gravity.TOP));
        setContentView(resultsOverlayRoot);
    }

        private void stopCandidateValidation() {
        // Product cards no longer use a hidden validator WebView.
        if (validatorWebView != null) {
            validatorWebView.stopLoading();
            if (validatorWebView.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup)validatorWebView.getParent()).removeView(validatorWebView);
            validatorWebView.destroy();
            validatorWebView=null;
        }
    }

    // Each browser builds its own product cards on its own serial worker.
    // Completed cards are inserted into the one shared public gallery.
    private void queueLensProductCard(LensJob job, String productUrl, String lensImageUrl) {
        if (job == null || job.generation != batchGeneration
                || productUrl == null || productUrl.isEmpty()
                || lensImageUrl == null || lensImageUrl.isEmpty()) return;
        BrowserSession session = job.browserSession;
        if (session == null || session.deleted) return;
        final String key = productUrl + "|" + lensImageUrl;
        if (displayedProductKeys.contains(key) || pendingProductKeys.contains(key)) return;
        synchronized (session) {
            if (session.displayedKeys.contains(key) || !session.pendingKeys.add(key)) return;
            session.pendingCardTasks++;
            session.waitingCardTasks.addLast(() -> {
                Bitmap bitmap = null;
                for (int attempt = 0; attempt < 3 && bitmap == null; attempt++) {
                    if (attempt > 0) {
                        try { Thread.sleep(700L * attempt); }
                        catch (InterruptedException interrupted) {
                            Thread.currentThread().interrupt();
                            break;
                        }
                    }
                    bitmap = downloadProductImage(lensImageUrl);
                }
                final Bitmap downloaded = bitmap;
                runOnUiThread(() -> {
                    session.pendingKeys.remove(key);
                    pendingProductKeys.remove(key);
                    if (job.generation == batchGeneration
                            && !session.displayedKeys.contains(key)
                            && !displayedProductKeys.contains(key)
                            && downloaded != null) {
                        addLensProductCard(downloaded, productUrl);
                        session.displayedKeys.add(key);
                        displayedProductKeys.add(key);
                        updateGalleryStatusCounter();
                    } else if (downloaded != null && !downloaded.isRecycled()) {
                        downloaded.recycle();
                    }
                    synchronized (session) {
                        session.pendingCardTasks = Math.max(0, session.pendingCardTasks - 1);
                        session.cardTaskRunning = false;
                    }
                    maybeReleaseBrowserCardWorker(session);
                    scheduleCardWaveDrain(job.generation);
                });
            });
        }
        pendingProductKeys.add(key);
        dispatchBrowserCardTasks(session, job.generation);
    }

    private void maybeReleaseBrowserCardWorker(BrowserSession session) {
        if (session == null || session.releasedJobs < session.expectedJobs) return;
        synchronized (session) {
            if (session.pendingCardTasks != 0 || session.cardTaskRunning
                    || !session.waitingCardTasks.isEmpty()) return;
            if (!session.deleted) {
                session.deleted = true;
                session.cardWorker.shutdown();
            }
        }
    }

    private String imageDedupKey(String imageUrl) {
        try {
            URI uri = new URI(imageUrl);
            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(java.util.Locale.US);
            String path = uri.getPath() == null ? imageUrl : uri.getPath();
            return host + path.toLowerCase(java.util.Locale.US);
        } catch (Exception ignored) {
            return imageUrl == null ? "" : imageUrl.split("\\?")[0];
        }
    }

    private void revealProductGallery() {
        if (galleryDisplayed || galleryPanel == null || mainView == null
                || resultsOverlayRoot == null) return;
        galleryDisplayed = true;
        mainView.setVisibility(View.GONE);
        if (galleryStatus != null) updateGalleryStatusCounter();

        resultsOverlayRoot.post(() -> {
            if (galleryPanel == null || resultsOverlayRoot == null) return;
            int measuredHeight = resultsOverlayRoot.getHeight();
            final int fullHeight = measuredHeight > 0
                    ? measuredHeight : getResources().getDisplayMetrics().heightPixels;
            final int initialHeight = Math.min(
                    Math.max(dp(1), (int)(fullHeight * 0.55f)), fullHeight);
            FrameLayout.LayoutParams params =
                    (FrameLayout.LayoutParams) galleryPanel.getLayoutParams();
            params.height = initialHeight;
            params.gravity = Gravity.BOTTOM;
            galleryPanel.setLayoutParams(params);
            galleryPanel.setVisibility(View.VISIBLE);

            galleryExpandRunnable = () -> {
                if (galleryPanel == null || resultsOverlayRoot == null
                        || galleryPanel.getVisibility() != View.VISIBLE) return;
                int measuredTargetHeight = resultsOverlayRoot.getHeight();
                final int targetHeight = measuredTargetHeight > 0
                        ? measuredTargetHeight : fullHeight;
                android.animation.ValueAnimator animator =
                        android.animation.ValueAnimator.ofInt(initialHeight, targetHeight);
                animator.setDuration(1300L);
                animator.setInterpolator(new android.view.animation.DecelerateInterpolator(1.6f));
                animator.addUpdateListener(animation -> {
                    if (galleryPanel == null) return;
                    FrameLayout.LayoutParams animatedParams =
                            (FrameLayout.LayoutParams) galleryPanel.getLayoutParams();
                    animatedParams.height = (Integer) animation.getAnimatedValue();
                    galleryPanel.setLayoutParams(animatedParams);
                });
                animator.start();
            };
            galleryRevealHandler.postDelayed(galleryExpandRunnable, 5000L);
        });
    }

    // Per-image sections are intentionally disabled: results belong to the
    // owning isolated BrowserSession, while the unified gallery is separate.
    private void createLensJobResultSection(LensJob job) { }


    private void addLensProductCard(Bitmap bitmap,String url) {
        if(bitmap==null||galleryGrid==null)return;
        revealProductGallery();
        if(galleryCardCount%2==0){
            currentGalleryRow=new LinearLayout(this);
            currentGalleryRow.setOrientation(LinearLayout.HORIZONTAL);
            galleryGrid.addView(currentGalleryRow,new LinearLayout.LayoutParams(-1,-2));
        }
        FrameLayout card=new FrameLayout(this);
        android.graphics.drawable.GradientDrawable cardOutline =
                new android.graphics.drawable.GradientDrawable();
        cardOutline.setColor(0xFFFFFFFF);
        cardOutline.setCornerRadius(dp(14));
        cardOutline.setStroke(dp(3), 0xFFE53935);
        card.setBackground(cardOutline);
        card.setClipToOutline(true);
        card.setElevation(dp(2));
        ImageView image=new ImageView(this);
        image.setImageBitmap(bitmap);
        image.setScaleType(ImageView.ScaleType.CENTER_CROP);
        image.setBackgroundColor(0xFFE8EBF0);
        card.addView(image,new FrameLayout.LayoutParams(-1,-1));
        LinearLayout.LayoutParams params=new LinearLayout.LayoutParams(0,dp(174),1f);
        params.setMargins(dp(5),dp(4),dp(5),dp(4));
        currentGalleryRow.addView(card,params);
        // Open the already-canonical product URL immediately on tap.
        // No reachability request or preflight check is performed.
        card.setOnClickListener(v -> openProductFromCard(url));
        // Keep each row at two weighted slots. A temporary spacer after
        // the first card changes row measurement when the next card arrives.
        galleryCardCount++;
        if(galleryStatus!=null)updateGalleryStatusCounter();
    }

    // Compatibility wrapper for the unused legacy candidate flow.
    private void addProductImageCard(Bitmap bitmap, String url) {
        addLensProductCard(bitmap, url);
    }

    private void openProductFromCard(String url) {
        if (resultsRoot == null || productPanel == null) return;
        galleryPanel.setVisibility(View.GONE);
        productPanel.setVisibility(View.VISIBLE);
        if (productWebView != null) {
            productPanel.removeView(productWebView);
            productWebView.destroy();
        }
        productWebView = new WebView(this);
        productWebView.getSettings().setJavaScriptEnabled(true);
        productWebView.getSettings().setDomStorageEnabled(true);
        productWebView.getSettings().setLoadWithOverviewMode(true);
        productWebView.getSettings().setUseWideViewPort(true);
        productWebView.setWebChromeClient(new WebChromeClient());
        productWebView.setWebViewClient(new WebViewClient());
        productPanel.addView(productWebView, new LinearLayout.LayoutParams(-1, 0, 1));
        productWebView.loadUrl(url);
    }

    private Bitmap downloadProductImage(String imageUrl) {
        HttpURLConnection connection = null;
        try {
            URL parsed = new URL(imageUrl);
            if (!"https".equalsIgnoreCase(parsed.getProtocol())
                    && !"http".equalsIgnoreCase(parsed.getProtocol())) return null;
            connection = (HttpURLConnection) parsed.openConnection();
            connection.setConnectTimeout(10000);
            connection.setReadTimeout(15000);
            connection.setInstanceFollowRedirects(true);
            connection.setRequestProperty("User-Agent",
                    "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36");
            try (InputStream input = connection.getInputStream()) {
                BitmapFactory.Options options = new BitmapFactory.Options();
                options.inSampleSize = 2;
                return BitmapFactory.decodeStream(input, null, options);
            }
        } catch (Exception ignored) {
            return null;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private static class SearchResult {
        String resultsPage;
        String responseHtml;
        Set<String> aliexpressUrls = new LinkedHashSet<>();
    }

    // Upload once per attempt, retrying transient network failures with
    // progressively longer timeouts. The prepared image bytes are reused.
    // HttpURLConnection and WebView share Android's process-wide cookie jar.
    // Wait for each response cookie to be committed before loading that result page.
    private void storeGoogleResponseCookies(CookieManager cookies,
            Map<String, List<String>> responseHeaders) throws Exception {
        if (responseHeaders == null) return;
        synchronized (googleCookieLock) {
            for (Map.Entry<String, List<String>> header : responseHeaders.entrySet()) {
                if (header.getKey() == null || !"Set-Cookie".equalsIgnoreCase(header.getKey())
                        || header.getValue() == null) continue;
                for (String cookie : header.getValue()) {
                    if (cookie == null || cookie.isEmpty()) continue;
                    CountDownLatch saved = new CountDownLatch(1);
                    runOnUiThread(() -> cookies.setCookie("https://lens.google.com", cookie,
                            success -> saved.countDown()));
                    if (!saved.await(10, TimeUnit.SECONDS))
                        throw new java.io.IOException("انتهت مهلة حفظ جلسة Google");
                }
            }
            cookies.flush();
        }
    }

    private SearchResult googleLensSearch(byte[] imageBytes, CookieManager googleCookies) throws Exception {
        if (imageBytes == null || imageBytes.length == 0) throw new Exception("الصورة غير جاهزة للرفع");
        Exception lastError = null;
        for (int attempt = 1; attempt <= 3; attempt++) {
            HttpURLConnection c = null;
            try {
                c = (HttpURLConnection) new URL("https://lens.google.com/v3/upload?q=AliExpress").openConnection();
                String existingCookies = googleCookies.getCookie("https://lens.google.com");
                if (existingCookies != null && !existingCookies.isEmpty()) {
                    c.setRequestProperty("Cookie", existingCookies);
                }
                String boundary = "----PicImageSearchLensBoundary7MA4YWxk";
                c.setRequestMethod("POST");
                c.setConnectTimeout(30000);
                c.setReadTimeout(180000);
                c.setInstanceFollowRedirects(true);
                c.setDoOutput(true);
                c.setRequestProperty("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36");
                c.setRequestProperty("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8");
                c.setRequestProperty("Origin", "https://lens.google.com");
                c.setRequestProperty("Referer", "https://lens.google.com/");
                c.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary);

                ByteArrayOutputStream body = new ByteArrayOutputStream();
                write(body, "--" + boundary + "\r\nContent-Disposition: form-data; name=\"encoded_image\"; filename=\"image.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n");
                body.write(imageBytes);
                write(body, "\r\n--" + boundary + "--\r\n");
                byte[] requestBody = body.toByteArray();
                c.setFixedLengthStreamingMode(requestBody.length);
                final int attemptNumber = attempt;
                runOnUiThread(() -> status.setText("جارٍ رفع الصورة إلى Google Lens (المحاولة " + attemptNumber + " من 3)..."));
                try (OutputStream out = c.getOutputStream()) {
                    int offset = 0;
                    while (offset < requestBody.length) {
                        int count = Math.min(16 * 1024, requestBody.length - offset);
                        out.write(requestBody, offset, count);
                        offset += count;
                    }
                    out.flush();
                }

                // Reaching this point means the complete multipart body was written
                // and closed. Now wait for Google's HTTP acknowledgement.
                runOnUiThread(() -> status.setText("اكتمل إرسال الصورة. ننتظر تأكيد Google لاستلامها..."));
                int code = c.getResponseCode();
                Map<String, List<String>> responseHeaders = c.getHeaderFields();
                storeGoogleResponseCookies(googleCookies, responseHeaders);
                if (code == 408 || code == 429 || code >= 500) {
                    throw new java.io.IOException("Google Lens HTTP " + code);
                }
                InputStream stream = code >= 400 ? c.getErrorStream() : c.getInputStream();
                String html = readAll(stream);
                String resultUrl = c.getURL().toString();
                if (code < 200 || code >= 300) {
                    throw new java.io.IOException("لم يؤكد Google استلام الصورة (HTTP " + code + ")");
                }
                URI confirmedUri = new URI(resultUrl);
                String confirmedHost = confirmedUri.getHost();
                boolean googleHost = confirmedHost != null
                        && (confirmedHost.equalsIgnoreCase("google.com")
                        || confirmedHost.toLowerCase(java.util.Locale.US).endsWith(".google.com"));
                if (!googleHost || html.trim().isEmpty()) {
                    throw new java.io.IOException("رد Google غير صالح بعد الرفع (HTTP " + code
                            + ", host=" + confirmedHost + ", body=" + html.length() + " حرف)");
                }
                String lowerHtml = html.toLowerCase(java.util.Locale.US);
                if (lowerHtml.contains("unusual traffic")
                        || lowerHtml.contains("our systems have detected")
                        || lowerHtml.contains("sorry/index")
                        || lowerHtml.contains("accounts.google.com/signin")) {
                    throw new java.io.IOException("Google أعاد صفحة تحقق أو تسجيل دخول بدل نتائج الصورة");
                }
                runOnUiThread(() -> status.setText("أكد Google استلام الصورة. جارٍ فتح نتائج Lens..."));

                SearchResult result = new SearchResult();
                result.resultsPage = resultUrl;
                result.responseHtml = html;
                Matcher embedded = Pattern.compile("(?i)https?[^\\s\\\"'<>]*aliexpress\\.com[^\\s\\\"'<>]*").matcher(html);
                while (embedded.find()) addGoogleResult(result, embedded.group());
                return result;
            } catch (Exception e) {
                lastError = e;
                if (attempt == 3 || (e instanceof Exception && e.getMessage() != null
                        && e.getMessage().startsWith("Google Lens HTTP ")
                        && !e.getMessage().contains("408") && !e.getMessage().contains("429")
                        && !e.getMessage().matches(".*HTTP 5[0-9][0-9].*"))) {
                    break;
                }
                runOnUiThread(() -> status.setText("الاتصال بطيء أو انقطع. سنعيد رفع الصورة تلقائيًا..."));
                try {
                    Thread.sleep(1500L * attempt);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new Exception("تم إيقاف البحث");
                }
            } finally {
                if (c != null) c.disconnect();
            }
        }
        throw new Exception("تعذر رفع الصورة بعد 3 محاولات. تحقق من الاتصال ثم أعد المحاولة. السبب: "
                + (lastError == null ? "Network error" : safeMessage(lastError)));
    }

    private void addGoogleResult(SearchResult result, String raw) {
        if (raw == null || raw.isEmpty()) return;

        // Lens can return JSON-escaped, percent-encoded or Google-wrapped URLs.
        LinkedHashSet<String> candidates = new LinkedHashSet<>();
        String value = decode(raw).replace("\\/", "/").replace("\\u0026", "&");
        candidates.add(value);
        String decoded = value;
        for (int i = 0; i < 3; i++) {
            try {
                String next = java.net.URLDecoder.decode(decoded, "UTF-8");
                if (next.equals(decoded)) break;
                decoded = next;
                candidates.add(decoded);
            } catch (Exception ignored) { break; }
        }

        Pattern direct = Pattern.compile("(?i)https?://[^\\s\\\"'<>\\\\]*aliexpress\\.com[^\\s\\\"'<>\\\\]*");
        for (String candidate : new ArrayList<>(candidates)) {
            Matcher matcher = direct.matcher(candidate.replace("\\/", "/").replace("&amp;", "&"));
            while (matcher.find()) candidates.add(matcher.group());
        }

        for (String candidate : candidates) {
            String u = cleanUrl(candidate.trim()).replace("\\/", "/");
            try {
                if (u.startsWith("/")) u = "https://www.google.com" + u;
                URI parsed = new URI(u);
                String host = parsed.getHost();

                if (isAliExpress(u) && isProductUrl(u)) {
                    String canonicalUrl = canonicalAliExpressProductUrl(u);
                    if (canonicalUrl != null) result.aliexpressUrls.add(canonicalUrl);
                    continue;
                }

                // Unwrap Google redirect destinations such as url, q and imgrefurl.
                String query = parsed.getRawQuery();
                if (query != null && (host == null || host.toLowerCase(java.util.Locale.US).contains("google."))) {
                    for (String part : query.split("&")) {
                        int eq = part.indexOf('=');
                        if (eq <= 0) continue;
                        String key = part.substring(0, eq).toLowerCase(java.util.Locale.US);
                        if (key.equals("q") || key.equals("url") || key.equals("imgrefurl")
                                || key.equals("adurl") || key.equals("target") || key.equals("redirect")
                                || key.equals("redirect_url") || key.equals("href")) {
                            String destination = java.net.URLDecoder.decode(part.substring(eq + 1), "UTF-8");
                            if (destination.toLowerCase(java.util.Locale.US).contains("aliexpress")) {
                                addGoogleResult(result, destination);
                            }
                        }
                    }
                }
            } catch (Exception ignored) {
                // Keep checking the other URL representations returned by Lens.
            }
        }
    }
    // Resize and recompress uploads so large camera photos do not trigger HTTP 413.
    private byte[] makeUploadImage(Uri image) throws Exception {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        try (InputStream in = getContentResolver().openInputStream(image)) {
            if (in == null) throw new Exception("تعذرت قراءة الصورة");
            BitmapFactory.decodeStream(in, null, bounds);
        }
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0)
            throw new Exception("صيغة الصورة غير مدعومة");
        int sample = 1;
        while (Math.max(bounds.outWidth / sample, bounds.outHeight / sample) > 1400)
            sample *= 2;
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inSampleSize = sample;
        Bitmap bitmap;
        try (InputStream in = getContentResolver().openInputStream(image)) {
            if (in == null) throw new Exception("تعذرت قراءة الصورة");
            bitmap = BitmapFactory.decodeStream(in, null, options);
        }
        if (bitmap == null) throw new Exception("تعذر تجهيز الصورة");
        try {
            int quality = 82;
            ByteArrayOutputStream compressed = new ByteArrayOutputStream();
            bitmap.compress(Bitmap.CompressFormat.JPEG, quality, compressed);
            while (compressed.size() > 1200 * 1024 && quality > 48) {
                quality -= 8;
                compressed.reset();
                bitmap.compress(Bitmap.CompressFormat.JPEG, quality, compressed);
            }
            return compressed.toByteArray();
        } finally {
            bitmap.recycle();
        }
    }

    // Convert Lens product links to one stable AliExpress item URL without
    // requesting the product page. Unknown or malformed product IDs are rejected.
    private String canonicalAliExpressProductUrl(String candidate) {
        try {
            URI uri = new URI(candidate);
            if (!isAliExpress(candidate)) return null;
            String path = uri.getPath();
            if (path == null) return null;
            Matcher matcher = Pattern.compile("(?i)/(?:item|i)/(\\d{10,20})(?:\\.html)?/?").matcher(path);
            if (!matcher.find()) return null;
            String productId = matcher.group(1);
            return "https://www.aliexpress.com/item/" + productId + ".html";
        } catch (Exception ignored) {
            return null;
        }
    }

    private boolean isProductUrl(String candidate) {
        try {
            URI uri = new URI(candidate);
            String host = uri.getHost();
            String path = uri.getPath();
            return host != null && (host.equalsIgnoreCase("aliexpress.com")
                    || host.toLowerCase(java.util.Locale.US).endsWith(".aliexpress.com"))
                    && path != null && (path.matches("(?i).*/item/[0-9]+(?:[.]html)?/?")
                    || path.matches("(?i).*/i/[0-9]+[.]html/?"));
        } catch (Exception ignored) { return false; }
    }

    // Use Google's interactive Lens site and its own file upload in one WebView session.
    private void showLensBrowser() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackgroundColor(0xFFFFFFFF);

        Button back = new Button(this);
        back.setText("رجوع لاختيار صورة أخرى");
        page.addView(back, new LinearLayout.LayoutParams(-1, -2));

        TextView hint = new TextView(this);
        hint.setText("اضغط «تحميل صورة» في Google Lens. سيختار التطبيق الصورة التي حددتها تلقائيًا لبدء البحث.");
        hint.setTextSize(14);
        hint.setPadding(12, 8, 12, 8);
        hint.setTextColor(0xFF263247);
        page.addView(hint, new LinearLayout.LayoutParams(-1, -2));

        productWebView = new WebView(this);
        WebSettings settings = productWebView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);
        settings.setSupportMultipleWindows(true);
        settings.setAllowFileAccess(true);
        settings.setUserAgentString("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36");

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(productWebView, true);

        productWebView.setWebViewClient(new WebViewClient());
        productWebView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView webView, ValueCallback<Uri[]> callback,
                    FileChooserParams params) {
                if (lensFileCallback != null) {
                    lensFileCallback.onReceiveValue(null);
                    lensFileCallback = null;
                }
                lensFileCallback = callback;
                if (selectedImage != null) {
                    lensFileCallback.onReceiveValue(new Uri[]{selectedImage});
                    lensFileCallback = null;
                } else {
                    lensFileCallback.onReceiveValue(null);
                    lensFileCallback = null;
                }
                return true;
            }
        });

        page.addView(productWebView, new LinearLayout.LayoutParams(-1, 0, 1));
        back.setOnClickListener(v -> {
            if (lensFileCallback != null) {
                lensFileCallback.onReceiveValue(null);
                lensFileCallback = null;
            }
            if (productWebView != null) {
                productWebView.stopLoading();
                productWebView.destroy();
                productWebView = null;
            }
            setContentView(mainView);
        });

        setContentView(page);
        productWebView.loadUrl("https://lens.google.com/upload?hl=en");
    }

    // Show only verified AliExpress product URLs; hide search and category pages.
    private void showProductLinks(List<String> urls) {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(24, 28, 24, 20);
        page.setBackgroundColor(0xFFF7F8FA);

        TextView heading = new TextView(this);
        heading.setText("روابط المنتجات على AliExpress");
        heading.setTextSize(20);
        heading.setTypeface(null, Typeface.BOLD);
        heading.setTextColor(0xFF172033);
        page.addView(heading);

        ScrollView scroll = new ScrollView(this);
        LinearLayout links = new LinearLayout(this);
        links.setOrientation(LinearLayout.VERTICAL);
        for (String url : urls) {
            TextView link = new TextView(this);
            link.setText(url);
            link.setTextSize(14);
            link.setTextColor(0xFF1267B2);
            link.setTextIsSelectable(true);
            link.setPadding(12, 16, 12, 16);
            links.addView(link, new LinearLayout.LayoutParams(-1, -2));
            link.setOnClickListener(v -> open(url));
            View separator = new View(this);
            separator.setBackgroundColor(0xFFD9DEE7);
            links.addView(separator, new LinearLayout.LayoutParams(-1, 1));
        }
        scroll.addView(links);
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        Button back = new Button(this);
        back.setText("بحث عن صورة أخرى");
        page.addView(back, new LinearLayout.LayoutParams(-1, -2));
        back.setOnClickListener(v -> setContentView(mainView));
        setContentView(page);
    }

    private boolean isProductReachable(String candidate) {
        try {
            HttpURLConnection c = (HttpURLConnection) new URL(candidate).openConnection();
            c.setRequestMethod("GET");
            c.setInstanceFollowRedirects(true);
            c.setConnectTimeout(12000);
            c.setReadTimeout(15000);
            c.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/125.0 Mobile Safari/537.36");
            int code = c.getResponseCode();
            String finalUrl = c.getURL().toString();
            c.disconnect();
            return code >= 200 && code < 400 && isAliExpress(finalUrl)
                    && (finalUrl.contains("/item/") || finalUrl.matches(".*/i/\\d+\\.html.*"));
        } catch (Exception ignored) { return false; }
    }

    private static boolean isAliExpress(String u) {
        try {
            String host = new URI(u).getHost();
            return host != null && (host.equalsIgnoreCase("aliexpress.com")
                    || host.toLowerCase().endsWith(".aliexpress.com"));
        } catch (Exception ignored) { return false; }
    }

    private static String cleanUrl(String u) {
        return u.replace("&amp;", "&").replace("\\u0026", "&").replaceAll("[),.;]+$", "");
    }
    private static String decode(String s) {
        return s.replace("&amp;", "&").replace("\\u003d", "=").replace("\\u0026", "&")
                .replace("\\/", "/").replace("&quot;", "\"").replace("&#39;", "'");
    }
    private static void write(OutputStream out, String s) throws Exception { out.write(s.getBytes("UTF-8")); }
    private static String readAll(InputStream in) throws Exception {
        if (in == null) return "";
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[8192]; int n;
        while ((n = in.read(buf)) != -1) b.write(buf, 0, n);
        return b.toString("UTF-8");
    }
    private static String safeMessage(Exception e) {
        String m = e.getMessage(); return m == null ? e.getClass().getSimpleName() : m;
    }
    // Try AliExpress product URLs in Lens order. Failed navigation, HTTP errors,
    // captcha/login redirects, and non-product destinations advance to the next URL.
    private void openProductCandidates(List<String> urls, int index) {
        if (index >= urls.size()) {
            if (galleryStatus != null) {
                updateGalleryStatusCounter();
            }
            stopCandidateValidation();
            return;
        }

        final int attempt = index;
        final String candidate = urls.get(index);
        final boolean[] handled = {false};

        stopCandidateValidation();
        validatorWebView = new WebView(this);
        validatorWebView.setVisibility(View.INVISIBLE);
        validatorWebView.setAlpha(0f);
        validatorWebView.getSettings().setJavaScriptEnabled(true);
        validatorWebView.getSettings().setDomStorageEnabled(true);
        validatorWebView.getSettings().setLoadsImagesAutomatically(true);
        validatorWebView.getSettings().setUserAgentString(
                "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36");
        resultsRoot.addView(validatorWebView, new LinearLayout.LayoutParams(1, 1));

        Runnable failAndContinue = () -> {
            if (handled[0]) return;
            handled[0] = true;
            stopCandidateValidation();
            if (galleryStatus != null) {
                updateGalleryStatusCounter();
            }
            uiHandler.postDelayed(() -> openProductCandidates(urls, attempt + 1), 450);
        };

        validatorWebView.setWebViewClient(new WebViewClient() {
            @Override public void onReceivedError(WebView view, android.webkit.WebResourceRequest request,
                    android.webkit.WebResourceError error) {
                if (request.isForMainFrame()) failAndContinue.run();
            }

            @Override public void onReceivedHttpError(WebView view, android.webkit.WebResourceRequest request,
                    android.webkit.WebResourceResponse response) {
                if (request.isForMainFrame() && response.getStatusCode() >= 400) {
                    failAndContinue.run();
                }
            }

            @Override public void onPageFinished(WebView view, String loadedUrl) {
                if (handled[0]) return;
                String finalUrl = view.getUrl();
                if (finalUrl == null || !isProductUrl(finalUrl)) {
                    failAndContinue.run();
                    return;
                }
                // Accept only AliExpress product-media CDN images. Generic page
                // metadata can point to the AliExpress logo, so it is never trusted
                // unless it is hosted on a product-image CDN.
                String script = "(function(){"
                        + "function good(u){try{var x=new URL(u,location.href),h=x.hostname.toLowerCase(),p=x.pathname.toLowerCase();"
                        + "if(!/^https?:$/.test(x.protocol))return false;"
                        + "if(!(h.endsWith('alicdn.com')||h.endsWith('aliexpress-media.com')))return false;"
                        + "if(/logo|icon|sprite|avatar|placeholder|loading|default|store_badge/i.test(p))return false;"
                        + "return true;}catch(e){return false;}}"
                        + "var candidates=[];"
                        + "function add(u,score){if(u&&good(u))candidates.push({u:new URL(u,location.href).href,s:score});}"
                        + "document.querySelectorAll('meta[property=\\\"og:image\\\"],meta[name=\\\"twitter:image\\\"]').forEach(function(m){add(m.content,2);});"
                        + "document.querySelectorAll('script[type=\\\"application/ld+json\\\"]').forEach(function(s){try{"
                        + "var j=JSON.parse(s.textContent);function walk(o){if(!o)return;if(Array.isArray(o)){o.forEach(walk);return;}"
                        + "if(typeof o==='object'){if(o['@type']==='Product'||(Array.isArray(o['@type'])&&o['@type'].indexOf('Product')>=0)){"
                        + "var im=o.image;if(typeof im==='string')add(im,8);else if(Array.isArray(im))im.forEach(function(v){add(typeof v==='string'?v:v&&v.url,8);});"
                        + "else if(im&&im.url)add(im.url,8);}Object.keys(o).forEach(function(k){if(k!=='image')walk(o[k]);});}}walk(j);"
                        + "}catch(e){}});"
                        + "Array.from(document.querySelectorAll('img')).forEach(function(i){"
                        + "var u=i.currentSrc||i.src||i.getAttribute('data-src')||i.getAttribute('data-lazy-src')||i.getAttribute('image-src');"
                        + "var w=i.naturalWidth||i.width||0,h=i.naturalHeight||i.height||0;"
                        + "if(w>=160&&h>=160)add(u,6+(w*h/1000000));"
                        + "['data-src','data-lazy-src','image-src','src'].forEach(function(k){var v=i.getAttribute(k);if(v)add(v,3);});"
                        + "});"
                        + "document.querySelectorAll('source[srcset],img[srcset]').forEach(function(i){var v=i.getAttribute('srcset');if(v){"
                        + "v.split(',').forEach(function(part){add(part.trim().split(/\\\\s+/)[0],4);});}});"
                        + "candidates.sort(function(a,b){return b.s-a.s;});"
                        + "var unique=[];var seen=new Set();candidates.forEach(function(x){if(!seen.has(x.u)){seen.add(x.u);unique.push(x.u);}});"
                        + "return JSON.stringify({page:location.href,image:unique.length?unique[0]:'',count:unique.length});"
                        + "})()";
                view.evaluateJavascript(script, value -> {
                    if (handled[0]) return;
                    try {
                        Object decoded = new org.json.JSONTokener(value == null ? "null" : value).nextValue();
                        String payload = decoded instanceof String ? (String) decoded : String.valueOf(decoded);
                        org.json.JSONObject data = new org.json.JSONObject(payload);
                        String imageUrl = data.optString("image", "");
                        if (imageUrl.isEmpty() || (!imageUrl.startsWith("https://")
                                && !imageUrl.startsWith("http://"))) {
                            failAndContinue.run();
                            return;
                        }
                        handled[0] = true;
                        stopCandidateValidation();
                        if (galleryStatus != null) {
                            updateGalleryStatusCounter();
                        }
                        imageLoader.execute(() -> {
                            Bitmap bitmap = downloadProductImage(imageUrl);
                            if (bitmap != null) {
                                runOnUiThread(() -> addProductImageCard(bitmap, candidate));
                            }
                        });
                        // Start checking the next result immediately; image loading
                        // happens independently so cards appear as soon as each image arrives.
                        uiHandler.postDelayed(() -> openProductCandidates(urls, attempt + 1), 250);
                    } catch (Exception ignored) {
                        failAndContinue.run();
                    }
                });
            }
        });

        if (galleryStatus != null) {
            updateGalleryStatusCounter();
        }
        uiHandler.postDelayed(failAndContinue, 25000);
        try {
            validatorWebView.loadUrl(candidate);
        } catch (Exception e) {
            failAndContinue.run();
        }
    }

    // Manual retry from the result list remains available.
    private void open(String url) {
        ArrayList<String> one = new ArrayList<>();
        one.add(url);
        openProductCandidates(one, 0);
    }

    @Override public void onBackPressed() {
        if (productPanel != null && productPanel.getVisibility() == View.VISIBLE
                && galleryPanel != null) {
            if (productWebView != null && productWebView.canGoBack()) {
                productWebView.goBack();
                return;
            }
            if (productWebView != null) {
                productWebView.stopLoading();
                productPanel.removeView(productWebView);
                productWebView.destroy();
                productWebView = null;
            }
            productPanel.setVisibility(View.GONE);
            galleryPanel.setVisibility(View.VISIBLE);
            return;
        }
        if (productWebView != null && productWebView.canGoBack()) {
            productWebView.goBack();
        } else if (productWebView != null) {
            productWebView.stopLoading();
            productWebView.destroy();
            productWebView = null;
            setContentView(mainView);
        } else {
            super.onBackPressed();
        }
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        imageLoader.shutdownNow();
        super.onDestroy();
    }
}