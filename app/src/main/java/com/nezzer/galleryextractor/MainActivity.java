package com.nezzer.galleryextractor;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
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

public class MainActivity extends Activity {
    private final ExecutorService executor = Executors.newFixedThreadPool(4);
    private EditText linkInput;
    private TextView status;
    private ProgressBar progress;
    private GridLayout grid;
    private Button copyReportButton;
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
        subtitle.setText("استخرج الصور من رابط صفحة أو منشور، ثم أرسل الصورة إلى Nezzer.");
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
            android.content.ClipboardManager clipboard =
                (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            clipboard.setPrimaryClip(android.content.ClipData.newPlainText("Nezzer extraction report", lastReport));
            status.setText(status.getText() + "\\nتم نسخ التقرير. أرسله هنا.");
        });
        page.addView(copyReportButton, new LinearLayout.LayoutParams(-1, dp(48)));

        grid = new GridLayout(this);
        grid.setColumnCount(3);
        grid.setUseDefaultMargins(true);
        page.addView(grid, new LinearLayout.LayoutParams(-1, -2));
        setContentView(scroll);
    }

    private void acceptIncomingLink() {
        String incoming = null;
        if (getIntent() != null) {
            if (android.content.Intent.ACTION_SEND.equals(getIntent().getAction())) {
                incoming = getIntent().getStringExtra(android.content.Intent.EXTRA_TEXT);
            } else if (getIntent().getData() != null) {
                incoming = getIntent().getData().toString();
            }
        }
        if (incoming != null && !incoming.trim().isEmpty()) {
            linkInput.setText(incoming.trim());
            extractImages();
        }
    }

    private void extractImages() {
        String link = linkInput.getText().toString().trim();
        if (link.isEmpty()) { linkInput.setError("أدخل الرابط أولاً"); return; }
        if (link.matches("(?i)^https?://(?:www\\.)?facebook\\.com/share/(?:p|r)/.*")) {
            progress.setVisibility(View.VISIBLE);
            status.setText("جارٍ فتح رابط Facebook في WebView لحل رابط المشاركة...");
            FacebookLinkResolver.resolve(this, link, (resolved, error) -> {
                if (resolved == null || resolved.isEmpty()) {
                    progress.setVisibility(View.GONE);
                    JSONObject failure = new JSONObject();
                    JSONObject details = new JSONObject();
                    try {
                        failure.put("input", link);
                        failure.put("error", error == null ? "تعذر حل رابط Facebook" : error);
                        details.put("resolution_method", "android_webview");
                        details.put("resolved_url", JSONObject.NULL);
                        failure.put("diagnostics", details);
                        lastReport = failure.toString(2);
                    } catch (Exception ignored) {
                        lastReport = "تعذر إنشاء تقرير التشخيص: " + error;
                    }
                    copyReportButton.setVisibility(View.VISIBLE);
                    status.setText("تعذر تحويل رابط Facebook. انسخ تقرير التشخيص وأرسله لي.\\n" + (error == null ? "" : error));
                    return;
                }
                linkInput.setText(resolved);
                extractResolvedImages(resolved);
            });
            return;
        }
        extractResolvedImages(link);
    }

    private void extractResolvedImages(String link) {
        grid.removeAllViews();
        progress.setVisibility(View.VISIBLE);
        status.setText("جارٍ تحليل الرابط واستخراج الصور...");
        executor.execute(() -> {
            try {
                PyObject bridge = Python.getInstance().getModule("gallery_dl.android_bridge");
                PyObject result = bridge.callAttr("extract", link);
                JSONObject payload = new JSONObject(result.toString());
                JSONArray imageUrls = payload.optJSONArray("urls");
                List<String> urls = new ArrayList<>();
                if (imageUrls != null) {
                    for (int i = 0; i < imageUrls.length(); i++) {
                        String value = imageUrls.optString(i, "");
                        if (!value.isEmpty()) urls.add(value);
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
                    progress.setVisibility(View.GONE);
                    if (urls.isEmpty()) {
                        lastReport = reportText;
                        copyReportButton.setVisibility(View.VISIBLE);
                        status.setText("لم يتم العثور على صور.\\n" + error + "\\n\\nتقرير التشخيص:\\n" + reportText);
                        return;
                    }
                    lastReport = "";
                    copyReportButton.setVisibility(View.GONE);
                    status.setText("تم العثور على " + urls.size() + " صورة. اضغط على الصورة لإرسالها إلى Nezzer.");
                    showImages(urls);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    progress.setVisibility(View.GONE);
                    lastReport = "Exception: " + e.getClass().getName() + "\\nMessage: " + e.getMessage();
                    copyReportButton.setVisibility(View.VISIBLE);
                    status.setText("حدث خطأ أثناء الاستخراج: " + e.getMessage() + "\\n\\n" + lastReport);
                });
            }
        });
    }

    private void showImages(List<String> urls) {
        grid.removeAllViews();
        for (String imageUrl : urls) {
            ImageView image = new ImageView(this);
            image.setBackgroundColor(Color.rgb(230, 233, 239));
            image.setScaleType(ImageView.ScaleType.CENTER_CROP);
            GridLayout.LayoutParams params = new GridLayout.LayoutParams();
            params.width = dp(104); params.height = dp(116);
            params.setMargins(dp(3), dp(3), dp(3), dp(3));
            grid.addView(image, params);
            image.setOnClickListener(v -> downloadAndSend(imageUrl));
            executor.execute(() -> {
                Bitmap bitmap = loadBitmap(imageUrl);
                if (bitmap != null) runOnUiThread(() -> image.setImageBitmap(bitmap));
            });
        }
    }

    private Bitmap loadBitmap(String address) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(address).openConnection();
            connection.setConnectTimeout(12000); connection.setReadTimeout(18000);
            connection.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/125 Mobile Safari/537.36");
            connection.connect();
            try (InputStream input = connection.getInputStream()) { return BitmapFactory.decodeStream(input); }
        } catch (Exception ignored) { return null; }
        finally { if (connection != null) connection.disconnect(); }
    }

    private void downloadAndSend(String address) {
        status.setText("جارٍ تجهيز الصورة...");
        executor.execute(() -> {
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(address).openConnection();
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
                    while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                }
                Uri uri = FileProvider.getUriForFile(this, getPackageName() + ".provider", target);
                runOnUiThread(() -> sendToNezzer(uri));
            } catch (Exception e) {
                runOnUiThread(() -> status.setText("تعذر تنزيل الصورة: " + e.getMessage()));
            } finally { if (connection != null) connection.disconnect(); }
        });
    }

    private void sendToNezzer(Uri uri) {
        android.content.Intent intent = new android.content.Intent(android.content.Intent.ACTION_SEND);
        intent.setType("image/*");
        intent.putExtra(android.content.Intent.EXTRA_STREAM, uri);
        intent.addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.setPackage("com.cookiegames.smartcookie");
        try {
            startActivity(intent);
            status.setText("تم فتح Nezzer بالصورة المختارة.");
        } catch (Exception missing) {
            intent.setPackage(null);
            startActivity(android.content.Intent.createChooser(intent, "إرسال الصورة"));
            status.setText("اختر Nezzer من قائمة المشاركة.");
        }
    }

    @Override protected void onDestroy() {
        executor.shutdownNow();
        super.onDestroy();
    }
}
