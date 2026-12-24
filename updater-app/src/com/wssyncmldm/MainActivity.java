package com.wssyncmldm;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.MediaStore;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Native Samsung One UI Settings-Integrated Zero-PC Automatic Software Update App (SM-P615).
 *
 * - Integrated directly in Settings -> Software update via com.wssyncmldm aliases.
 * - Background Wi-Fi watcher notifies automatically whenever Samsung ships a new update.
 * - Downloads multi-part OTA chunks via Android 17 MediaStore.Downloads & verifies SHA-256.
 * - Writes /cache/recovery/openrecoveryscript (using ACCESS_CACHE_FILESYSTEM gid=cache) and
 *   reboots into bundled TWRP 3.7.0 for 100% AUTOMATIC zero-PC, zero-SD-card installation
 *   without wiping user data, automatically cleaning up the ZIP and rebooting back to One UI!
 */
public class MainActivity extends Activity {

    private static final String DEFAULT_OTA_URL =
            "https://raw.githubusercontent.com/__GITHUB_REPO__/main/ota.json";
    private static final String OTA_FILE_NAME = "SM-P615-OneUI-Update.zip";
    private static final String OTA_REL_DIR = Environment.DIRECTORY_DOWNLOADS + "/SoftwareUpdate/";

    private static String getTwrpOtaPath() {
        int userId = 0;
        try {
            userId = android.os.Process.myUid() / 100000;
        } catch (Throwable ignored) {
        }
        return "/data/media/" + userId + "/Download/SoftwareUpdate/" + OTA_FILE_NAME;
    }

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    private TextView tvStatusTitle;
    private TextView tvStatusBody;
    private TextView tvWhatsNew;
    private TextView tvCurrentInfo;
    private ProgressBar progressBar;
    private Button btnPrimary;

    private final List<String> pendingDownloadParts = new ArrayList<>();
    private long pendingTotalBytes = 0L;
    private String pendingSha256 = "";
    private String pendingVersionName = "";
    private Uri verifiedZipUri = null;

    private String getSysProp(String key, String fallback) {
        try {
            Class<?> sp = Class.forName("android.os.SystemProperties");
            Method get = sp.getMethod("get", String.class, String.class);
            String val = (String) get.invoke(null, key, fallback);
            return (val == null || val.isEmpty()) ? fallback : val;
        } catch (Throwable ignored) {
            return fallback;
        }
    }

    private int dp(int v) {
        return (int) TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private GradientDrawable roundedBox(int fillColor, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(fillColor);
        gd.setCornerRadius(dp(radiusDp));
        return gd;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Ensure silent Wi-Fi update watcher is scheduled
        UpdateCheckService.schedulePeriodicCheck(this);

        // Request POST_NOTIFICATIONS on Android 13+ as belt-and-suspenders backup to ROM default-permissions XML
        if (Build.VERSION.SDK_INT >= 33) {
            try {
                if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") != 0) {
                    requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 61502);
                }
            } catch (Throwable ignored) {
            }
        }

        boolean dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        int bgColor = dark ? Color.parseColor("#010101") : Color.parseColor("#F6F6F8");
        int cardColor = dark ? Color.parseColor("#17171A") : Color.parseColor("#FFFFFF");
        int textPrimary = dark ? Color.parseColor("#FAFAFA") : Color.parseColor("#111114");
        int textSecondary = dark ? Color.parseColor("#A1A1AA") : Color.parseColor("#52525B");
        int samsungBlue = Color.parseColor("#0381FE");

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(bgColor);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(24), dp(40), dp(24), dp(36));
        scroll.addView(root, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView header = new TextView(this);
        header.setText(getString(R.string.app_name));
        header.setTextSize(TypedValue.COMPLEX_UNIT_SP, 30);
        header.setTypeface(Typeface.DEFAULT_BOLD);
        header.setTextColor(textPrimary);
        root.addView(header);

        TextView sub = new TextView(this);
        sub.setText(getString(R.string.subtitle_channel));
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        sub.setTextColor(samsungBlue);
        sub.setPadding(0, dp(4), 0, dp(22));
        root.addView(sub);

        LinearLayout statusCard = new LinearLayout(this);
        statusCard.setOrientation(LinearLayout.VERTICAL);
        statusCard.setBackground(roundedBox(cardColor, 24));
        statusCard.setPadding(dp(20), dp(22), dp(20), dp(22));

        tvStatusTitle = new TextView(this);
        tvStatusTitle.setText(getString(R.string.btn_download_install));
        tvStatusTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 19);
        tvStatusTitle.setTypeface(Typeface.DEFAULT_BOLD);
        tvStatusTitle.setTextColor(textPrimary);
        statusCard.addView(tvStatusTitle);

        tvStatusBody = new TextView(this);
        tvStatusBody.setText(getString(R.string.status_idle));
        tvStatusBody.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        tvStatusBody.setTextColor(textSecondary);
        tvStatusBody.setPadding(0, dp(8), 0, dp(14));
        statusCard.addView(tvStatusBody);

        tvWhatsNew = new TextView(this);
        tvWhatsNew.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        tvWhatsNew.setTextColor(textPrimary);
        tvWhatsNew.setPadding(0, 0, 0, dp(14));
        tvWhatsNew.setVisibility(View.GONE);
        statusCard.addView(tvWhatsNew);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        LinearLayout.LayoutParams pbLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(10));
        pbLp.setMargins(0, 0, 0, dp(16));
        statusCard.addView(progressBar, pbLp);

        btnPrimary = new Button(this);
        btnPrimary.setText(getString(R.string.btn_download_install));
        btnPrimary.setTextColor(Color.WHITE);
        btnPrimary.setAllCaps(false);
        btnPrimary.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        btnPrimary.setTypeface(Typeface.DEFAULT_BOLD);
        btnPrimary.setBackground(roundedBox(samsungBlue, 26));
        btnPrimary.setPadding(dp(20), dp(12), dp(20), dp(12));
        btnPrimary.setGravity(Gravity.CENTER);
        btnPrimary.setOnClickListener(v -> onPrimaryClicked());
        statusCard.addView(btnPrimary, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        root.addView(statusCard, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        View spacer = new View(this);
        root.addView(spacer, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(16)));

        LinearLayout infoCard = new LinearLayout(this);
        infoCard.setOrientation(LinearLayout.VERTICAL);
        infoCard.setBackground(roundedBox(cardColor, 24));
        infoCard.setPadding(dp(20), dp(20), dp(20), dp(20));

        TextView infoTitle = new TextView(this);
        infoTitle.setText(getString(R.string.label_current));
        infoTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        infoTitle.setTypeface(Typeface.DEFAULT_BOLD);
        infoTitle.setTextColor(textPrimary);
        infoCard.addView(infoTitle);

        tvCurrentInfo = new TextView(this);
        tvCurrentInfo.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        tvCurrentInfo.setTextColor(textSecondary);
        tvCurrentInfo.setPadding(0, dp(8), 0, 0);
        tvCurrentInfo.setText(buildCurrentDeviceSummary());
        infoCard.addView(tvCurrentInfo);

        root.addView(infoCard, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        setContentView(scroll);

        if (getIntent() != null) {
            String act = getIntent().getAction();
            String cls = getIntent().getComponent() != null ? getIntent().getComponent().getClassName() : null;
            if ((cls != null && cls.endsWith("UserInitEntryActivity"))
                    || "sec.fota.action.SOFTWARE_UPDATE".equals(act)
                    || "com.p615.softwareupdate.ACTION_CHECK_UPDATE".equals(act)) {
                checkForUpdate();
            }
        }
    }

    private String buildCurrentDeviceSummary() {
        String oneUiRaw = getSysProp("ro.build.version.oneui", "90000");
        String oneUiHuman = oneUiRaw;
        try {
            int n = Integer.parseInt(oneUiRaw);
            oneUiHuman = (n / 10000) + "." + ((n % 10000) / 100);
        } catch (Exception ignored) {
        }
        String otaCode = getSysProp("ro.p615.ota.version_code", "1");
        String baseDev = getSysProp("ro.p615.ota.base_device", "SM-P625 + SM-X716B AI");
        return getString(
                R.string.device_summary_format,
                oneUiHuman,
                Build.VERSION.RELEASE,
                Build.DISPLAY,
                Build.VERSION.SECURITY_PATCH,
                baseDev,
                otaCode);
    }

    private void onPrimaryClicked() {
        if (verifiedZipUri != null) {
            confirmAutomaticInstall();
        } else if (!pendingDownloadParts.isEmpty()) {
            startDownload();
        } else {
            checkForUpdate();
        }
    }

    private void checkForUpdate() {
        btnPrimary.setEnabled(false);
        progressBar.setIndeterminate(true);
        progressBar.setVisibility(View.VISIBLE);
        tvStatusTitle.setText(getString(R.string.status_checking));
        tvStatusBody.setText("");

        final String otaUrl = getSysProp("ro.p615.ota.url", DEFAULT_OTA_URL);
        int parsed = 1;
        try {
            parsed = Integer.parseInt(getSysProp("ro.p615.ota.version_code", "1"));
        } catch (Exception ignored) {
        }
        final int currentCode = parsed;

        executor.execute(() -> {
            try {
                HttpURLConnection conn = openFollowingRedirects(otaUrl);
                StringBuilder sb = new StringBuilder();
                try (BufferedReader br = new BufferedReader(new InputStreamReader(conn.getInputStream()))) {
                    String line;
                    while ((line = br.readLine()) != null) sb.append(line);
                } finally {
                    conn.disconnect();
                }

                JSONObject obj = new JSONObject(sb.toString());
                int remoteCode = obj.optInt("versionCode", 0);
                String vName = obj.optString("versionName", "One UI Update");
                String dlUrl = obj.optString("downloadUrl", "");
                List<String> parts = new ArrayList<>();
                JSONArray partsArr = obj.optJSONArray("downloadParts");
                if (partsArr != null) {
                    for (int i = 0; i < partsArr.length(); i++) {
                        String u = partsArr.optString(i, "").trim();
                        if (!u.isEmpty()) parts.add(u);
                    }
                }
                if (parts.isEmpty() && !dlUrl.isEmpty()) {
                    parts.add(dlUrl);
                }
                String sha = obj.optString("sha256", "");
                String notes = obj.optString("changelog", "");
                String secPatch = obj.optString("securityPatch", "");
                int sizeMb = obj.optInt("sizeMB", 0);
                long totalBytes = obj.optLong("totalBytes", sizeMb > 0 ? sizeMb * 1048576L : 0L);

                mainHandler.post(() -> {
                    progressBar.setVisibility(View.GONE);
                    btnPrimary.setEnabled(true);
                    if (remoteCode > currentCode && !parts.isEmpty()) {
                        pendingDownloadParts.clear();
                        pendingDownloadParts.addAll(parts);
                        pendingTotalBytes = totalBytes;
                        pendingSha256 = sha;
                        pendingVersionName = vName;
                        tvStatusTitle.setText(getString(R.string.status_available));
                        tvStatusBody.setText(getString(
                                R.string.status_available_detail, vName, secPatch, sizeMb));
                        tvWhatsNew.setText(getString(R.string.label_whats_new) + ":\n" + notes);
                        tvWhatsNew.setVisibility(View.VISIBLE);
                        btnPrimary.setText(getString(R.string.btn_download_now));
                    } else {
                        tvStatusTitle.setText(getString(R.string.status_up_to_date));
                        tvStatusBody.setText(getString(
                                R.string.status_up_to_date_detail,
                                Math.max(remoteCode, currentCode),
                                vName));
                        btnPrimary.setText(getString(R.string.btn_download_install));
                    }
                });
            } catch (Exception e) {
                mainHandler.post(() -> {
                    progressBar.setVisibility(View.GONE);
                    btnPrimary.setEnabled(true);
                    tvStatusTitle.setText(getString(R.string.btn_download_install));
                    tvStatusBody.setText(getString(R.string.error_server_format, e.getMessage()));
                });
            }
        });
    }

    private HttpURLConnection openFollowingRedirects(String urlStr) throws Exception {
        String current = urlStr;
        for (int hops = 0; hops < 6; hops++) {
            HttpURLConnection conn = (HttpURLConnection) new URL(current).openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(20000);
            conn.setReadTimeout(45000);
            conn.setRequestProperty("User-Agent", "SM-P615-SoftwareUpdate/3.1");
            conn.setRequestProperty("Cache-Control", "no-cache");
            conn.setUseCaches(false);
            int code = conn.getResponseCode();
            if (code == HttpURLConnection.HTTP_MOVED_PERM
                    || code == HttpURLConnection.HTTP_MOVED_TEMP
                    || code == HttpURLConnection.HTTP_SEE_OTHER
                    || code == 307 || code == 308) {
                String loc = conn.getHeaderField("Location");
                conn.disconnect();
                if (loc == null || loc.isEmpty()) throw new Exception("Empty redirect");
                current = new URL(new URL(current), loc).toString();
                continue;
            }
            if (code != HttpURLConnection.HTTP_OK) {
                conn.disconnect();
                throw new Exception("HTTP " + code);
            }
            return conn;
        }
        throw new Exception("Too many redirects");
    }

    private void startDownload() {
        btnPrimary.setEnabled(false);
        progressBar.setIndeterminate(false);
        progressBar.setProgress(0);
        progressBar.setVisibility(View.VISIBLE);
        tvStatusTitle.setText(getString(R.string.status_downloading));
        tvStatusBody.setText(pendingVersionName);

        final List<String> partsToFetch = new ArrayList<>(pendingDownloadParts);
        final long expectedTotal = pendingTotalBytes;

        executor.execute(() -> {
            ContentResolver cr = getContentResolver();
            Uri targetUri = null;
            try {
                cr.delete(
                        MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                        MediaStore.MediaColumns.DISPLAY_NAME + "=? AND "
                                + MediaStore.MediaColumns.RELATIVE_PATH + "=?",
                        new String[]{OTA_FILE_NAME, OTA_REL_DIR});

                ContentValues values = new ContentValues();
                values.put(MediaStore.MediaColumns.DISPLAY_NAME, OTA_FILE_NAME);
                values.put(MediaStore.MediaColumns.MIME_TYPE, "application/zip");
                values.put(MediaStore.MediaColumns.RELATIVE_PATH, OTA_REL_DIR);
                values.put(MediaStore.MediaColumns.IS_PENDING, 1);

                targetUri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                if (targetUri == null) {
                    throw new Exception("MediaStore.Downloads insert failed");
                }

                long total = expectedTotal;
                long downloaded = 0;
                int lastPct = -1;

                try (OutputStream out = cr.openOutputStream(targetUri, "w")) {
                    if (out == null) throw new Exception("Cannot open download stream");
                    for (int idx = 0; idx < partsToFetch.size(); idx++) {
                        final int partNum = idx + 1;
                        final int partCount = partsToFetch.size();
                        if (partCount > 1) {
                            mainHandler.post(() -> tvStatusBody.setText(getString(
                                    R.string.status_part_progress,
                                    pendingVersionName,
                                    partNum,
                                    partCount)));
                        }
                        HttpURLConnection conn = openFollowingRedirects(partsToFetch.get(idx));
                        try {
                            long partLen = conn.getContentLengthLong();
                            if (partCount == 1 && total <= 0 && partLen > 0) {
                                total = partLen;
                            }
                            try (BufferedInputStream in = new BufferedInputStream(conn.getInputStream())) {
                                byte[] buf = new byte[65536];
                                int read;
                                while ((read = in.read(buf)) != -1) {
                                    out.write(buf, 0, read);
                                    downloaded += read;
                                    if (total > 0) {
                                        int pct = (int) Math.min(100L, (downloaded * 100L) / total);
                                        if (pct != lastPct) {
                                            lastPct = pct;
                                            final int p = pct;
                                            mainHandler.post(() -> progressBar.setProgress(p));
                                        }
                                    }
                                }
                            }
                        } finally {
                            conn.disconnect();
                        }
                    }
                    out.flush();
                }

                ContentValues done = new ContentValues();
                done.put(MediaStore.MediaColumns.IS_PENDING, 0);
                cr.update(targetUri, done, null, null);

                if (!pendingSha256.isEmpty()) {
                    mainHandler.post(() -> {
                        progressBar.setIndeterminate(true);
                        tvStatusTitle.setText(getString(R.string.status_verifying));
                    });
                    MessageDigest md = MessageDigest.getInstance("SHA-256");
                    try (InputStream fis = cr.openInputStream(targetUri)) {
                        if (fis == null) throw new Exception("Cannot verify downloaded OTA");
                        byte[] buf = new byte[65536];
                        int r;
                        while ((r = fis.read(buf)) != -1) md.update(buf, 0, r);
                    }
                    StringBuilder hex = new StringBuilder();
                    for (byte b : md.digest()) hex.append(String.format("%02x", b));
                    if (!hex.toString().equalsIgnoreCase(pendingSha256)) {
                        cr.delete(targetUri, null, null);
                        throw new SecurityException(getString(R.string.error_sha_mismatch));
                    }
                }

                verifiedZipUri = targetUri;
                mainHandler.post(() -> {
                    progressBar.setVisibility(View.GONE);
                    btnPrimary.setEnabled(true);
                    tvStatusTitle.setText(pendingVersionName);
                    tvStatusBody.setText(getString(R.string.status_ready));
                    btnPrimary.setText(getString(R.string.btn_install_now));
                });
            } catch (Exception e) {
                if (targetUri != null) {
                    try {
                        cr.delete(targetUri, null, null);
                    } catch (Throwable ignored) {
                    }
                }
                mainHandler.post(() -> {
                    progressBar.setVisibility(View.GONE);
                    btnPrimary.setEnabled(true);
                    tvStatusTitle.setText(getString(R.string.error_download_title));
                    tvStatusBody.setText(e.getMessage());
                });
            }
        });
    }

    /**
     * Writes TWRP OpenRecoveryScript into /cache/recovery/openrecoveryscript using
     * ACCESS_CACHE_FILESYSTEM (gid=cache) so TWRP installs the verified OTA automatically
     * without touching user data, deletes the temp ZIP, and reboots straight back into One UI!
     */
    private boolean writeOpenRecoveryScript() {
        try {
            File recDir = new File("/cache/recovery");
            if (!recDir.exists()) {
                recDir.mkdirs();
            }
            File ors = new File(recDir, "openrecoveryscript");
            String otaPath = getTwrpOtaPath();
            String script = "install " + otaPath + "\n"
                    + "cmd rm -f " + otaPath + "\n"
                    + "reboot system\n";
            try (FileOutputStream fos = new FileOutputStream(ors)) {
                fos.write(script.getBytes(StandardCharsets.UTF_8));
                fos.flush();
                fos.getFD().sync();
            }
            ors.setReadable(true, false);
            return ors.isFile() && ors.length() > 10;
        } catch (Throwable ignored) {
            return false;
        }
    }

    private void confirmAutomaticInstall() {
        new AlertDialog.Builder(this)
                .setTitle(getString(R.string.btn_install_now))
                .setMessage(getString(R.string.dialog_auto_install_message))
                .setPositiveButton(getString(R.string.btn_install_confirm), (d, w) -> {
                    boolean scripted = writeOpenRecoveryScript();
                    if (!scripted) {
                        Toast.makeText(this, getString(R.string.toast_twrp_tap_fallback), Toast.LENGTH_LONG).show();
                    }
                    try {
                        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                        if (pm != null) pm.reboot("recovery");
                    } catch (Throwable t) {
                        Toast.makeText(this, getString(R.string.toast_manual_recovery), Toast.LENGTH_LONG).show();
                    }
                })
                .setNegativeButton(getString(R.string.btn_later), null)
                .show();
    }
}
