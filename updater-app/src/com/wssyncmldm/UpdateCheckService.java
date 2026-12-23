package com.wssyncmldm;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.Method;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.Executors;

/**
 * Ultra-lightweight Wi-Fi-only periodic checker (~1 KB JSON once per 24h).
 * Posts a native Samsung-style notification ONLY when a genuinely newer SM-P615 release exists.
 */
public class UpdateCheckService extends JobService {

    private static final int JOB_ID = 61501;
    private static final String CHANNEL_ID = "p615_software_update";
    private static final String DEFAULT_OTA_URL =
            "https://raw.githubusercontent.com/__GITHUB_REPO__/main/ota.json";

    public static void schedulePeriodicCheck(Context ctx) {
        try {
            JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js == null) return;
            ComponentName cn = new ComponentName(ctx, UpdateCheckService.class);
            JobInfo info = new JobInfo.Builder(JOB_ID, cn)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED)
                    .setPeriodic(24L * 60L * 60L * 1000L)
                    .setPersisted(true)
                    .build();
            js.schedule(info);
        } catch (Throwable ignored) {
        }
    }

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

    @Override
    public boolean onStartJob(JobParameters params) {
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                String otaUrl = getSysProp("ro.p615.ota.url", DEFAULT_OTA_URL);
                int currentCode = 1;
                try {
                    currentCode = Integer.parseInt(getSysProp("ro.p615.ota.version_code", "1"));
                } catch (Exception ignored) {
                }

                HttpURLConnection conn = (HttpURLConnection) new URL(otaUrl).openConnection();
                conn.setConnectTimeout(15000);
                conn.setReadTimeout(15000);
                conn.setRequestProperty("User-Agent", "SM-P615-SoftwareUpdate/3.0");
                if (conn.getResponseCode() == 200) {
                    StringBuilder sb = new StringBuilder();
                    try (BufferedReader br = new BufferedReader(new InputStreamReader(conn.getInputStream()))) {
                        String line;
                        while ((line = br.readLine()) != null) sb.append(line);
                    }
                    JSONObject obj = new JSONObject(sb.toString());
                    int remoteCode = obj.optInt("versionCode", 0);
                    String vName = obj.optString("versionName", "One UI Update");
                    String dlUrl = obj.optString("downloadUrl", "");
                    JSONArray parts = obj.optJSONArray("downloadParts");
                    boolean hasPayload = !dlUrl.isEmpty() || (parts != null && parts.length() > 0);
                    if (remoteCode > currentCode && hasPayload) {
                        postUpdateNotification(vName);
                    }
                }
                conn.disconnect();
            } catch (Throwable ignored) {
            } finally {
                jobFinished(params, false);
            }
        });
        return true;
    }

    private void postUpdateNotification(String versionName) {
        try {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID,
                    getString(R.string.app_name),
                    NotificationManager.IMPORTANCE_DEFAULT);
            nm.createNotificationChannel(ch);

            Intent launch = new Intent(this, MainActivity.class);
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            PendingIntent pi = PendingIntent.getActivity(
                    this, 0, launch, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

            Notification n = new Notification.Builder(this, CHANNEL_ID)
                    .setSmallIcon(R.drawable.ic_software_update)
                    .setContentTitle(getString(R.string.notif_update_title))
                    .setContentText(getString(R.string.notif_update_body, versionName))
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .build();
            nm.notify(61501, n);
        } catch (Throwable ignored) {
        }
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return false;
    }
}
