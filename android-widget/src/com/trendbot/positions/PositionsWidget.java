package com.trendbot.positions;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.PowerManager;
import android.view.View;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public class PositionsWidget extends AppWidgetProvider {
    static final String ACTION_REFRESH = "com.trendbot.positions.REFRESH";
    static final String ACTION_MANUAL = "com.trendbot.positions.MANUAL";
    private static final String PREFS = "positions_widget";
    private static final String KEY = "widget_key";
    private static final int[] ROWS = {
        R.id.row1, R.id.row2, R.id.row3, R.id.row4, R.id.row5, R.id.row6, R.id.row7, R.id.row8
    };
    private static final int[] SYMBOLS = {
        R.id.sym1, R.id.sym2, R.id.sym3, R.id.sym4, R.id.sym5, R.id.sym6, R.id.sym7, R.id.sym8
    };
    private static final int[] SIDES = {
        R.id.side1, R.id.side2, R.id.side3, R.id.side4, R.id.side5, R.id.side6, R.id.side7, R.id.side8
    };
    private static final int[] PNLS = {
        R.id.pnl1, R.id.pnl2, R.id.pnl3, R.id.pnl4, R.id.pnl5, R.id.pnl6, R.id.pnl7, R.id.pnl8
    };

    static String key(Context context) {
        return prefs(context).getString(KEY, "");
    }

    static void saveKey(Context context, String key) {
        prefs(context).edit().putString(KEY, key).apply();
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    @Override
    public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        schedule(context);
        refresh(context);
    }

    @Override
    public void onEnabled(Context context) {
        schedule(context);
    }

    @Override
    public void onDisabled(Context context) {
        RefreshService.stop(context);
        cancel(context);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        String action = intent.getAction();
        if (ACTION_MANUAL.equals(action)) {
            RefreshService.start(context);
            showUpdating(context);
            refresh(context);
        } else if (ACTION_REFRESH.equals(action) || Intent.ACTION_BOOT_COMPLETED.equals(action)) {
            schedule(context);
            refresh(context);
        }
    }

    private void schedule(Context context) {
        if (canStartInBackground(context)) RefreshService.start(context);
        AlarmManager alarms = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        Intent intent = new Intent(context, PositionsWidget.class);
        intent.setAction(ACTION_REFRESH);
        PendingIntent pending = PendingIntent.getBroadcast(
            context, 7, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        alarms.setRepeating(AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + 60_000, 60_000, pending);
    }

    private static boolean canStartInBackground(Context context) {
        if (Build.VERSION.SDK_INT < 23) return true;
        PowerManager power = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        return power != null && power.isIgnoringBatteryOptimizations(context.getPackageName());
    }

    private void cancel(Context context) {
        AlarmManager alarms = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        Intent intent = new Intent(context, PositionsWidget.class);
        intent.setAction(ACTION_REFRESH);
        PendingIntent pending = PendingIntent.getBroadcast(
            context, 7, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        alarms.cancel(pending);
    }

    private void refresh(Context context) {
        final PendingResult pending = goAsync();
        new Thread(new RefreshTask(context, pending)).start();
    }

    static void showUpdating(Context context) {
        RemoteViews views = baseViews(context);
        views.setTextViewText(R.id.meta, "Updating…");
        push(context, views);
    }

    static void refreshNow(Context context) {
        String textKey = key(context);
        RemoteViews views = baseViews(context);
        if (textKey.isEmpty()) {
            views.setTextViewText(R.id.total, "Open PnL");
            views.setTextViewText(R.id.meta, "Open Positions and log in");
            clearRows(views);
        } else {
            try {
                paint(views, fetch(textKey));
            } catch (Exception exc) {
                views.setTextViewText(R.id.total, "Open PnL");
                views.setTextViewText(R.id.meta, "Login expired. Open Positions and log in.");
                clearRows(views);
            }
        }
        push(context, views);
    }

    private static RemoteViews baseViews(Context context) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.widget);
        Intent open = new Intent(context, SetupActivity.class);
        PendingIntent tap = PendingIntent.getActivity(
            context, 1, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        views.setOnClickPendingIntent(R.id.header, tap);
        views.setOnClickPendingIntent(R.id.total, tap);
        Intent manual = new Intent(context, PositionsWidget.class);
        manual.setAction(ACTION_MANUAL);
        PendingIntent refresh = PendingIntent.getBroadcast(
            context, 3, manual, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        views.setOnClickPendingIntent(R.id.refresh, refresh);
        return views;
    }

    private static void push(Context context, RemoteViews views) {
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        int[] ids = manager.getAppWidgetIds(new ComponentName(context, PositionsWidget.class));
        manager.updateAppWidget(ids, views);
    }

    static JSONObject fetch(String key) throws Exception {
        String url = "http://165.245.183.179/api/widget?key=" + URLEncoder.encode(key, "UTF-8");
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(8000);
        conn.setUseCaches(false);
        int code = conn.getResponseCode();
        if (code != 200) throw new RuntimeException("widget http " + code);
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
            StringBuilder body = new StringBuilder();
            String line;
            while ((line = reader.readLine()) != null) body.append(line);
            return new JSONObject(body.toString());
        } finally {
            conn.disconnect();
        }
    }

    private static void paint(RemoteViews views, JSONObject data) throws Exception {
        double pnl = data.optDouble("pnl", 0);
        views.setTextViewText(R.id.total, money(pnl));
        views.setTextColor(R.id.total, pnl >= 0 ? 0xFF3DD68C : 0xFFFF6B7A);
        JSONArray rows = data.optJSONArray("positions");
        int count = rows == null ? 0 : rows.length();
        String stamp = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
        views.setTextViewText(R.id.meta, count + " open  ·  " + stamp);
        clearRows(views);
        int shown = Math.min(ROWS.length, count);
        for (int i = 0; i < shown; i++) {
            JSONObject row = rows.getJSONObject(i);
            double rowPnl = row.optDouble("pnl", 0);
            String side = row.optString("side", "");
            views.setViewVisibility(ROWS[i], View.VISIBLE);
            views.setTextViewText(SYMBOLS[i], row.optString("symbol", "").replace("USDT", ""));
            views.setTextViewText(SIDES[i], side);
            views.setTextColor(SIDES[i], "LONG".equals(side) ? 0xFF3DD68C : 0xFFFF6B7A);
            views.setTextViewText(PNLS[i], money(rowPnl));
            views.setTextColor(PNLS[i], rowPnl >= 0 ? 0xFF3DD68C : 0xFFFF6B7A);
        }
        if (count == 0) {
            views.setTextViewText(R.id.meta, "No open pairs  ·  " + stamp);
        } else if (count > ROWS.length) {
            views.setTextViewText(R.id.meta, count + " open  ·  +" + (count - ROWS.length) + " more  ·  " + stamp);
        }
    }

    private static void clearRows(RemoteViews views) {
        for (int id : ROWS) views.setViewVisibility(id, View.GONE);
    }

    static String money(double value) {
        String sign = value > 0 ? "+" : value < 0 ? "-" : "";
        return sign + "$" + String.format(Locale.US, "%.3f", Math.abs(value));
    }

    private static final class RefreshTask implements Runnable {
        private final Context context;
        private final PendingResult pending;

        RefreshTask(Context context, PendingResult pending) {
            this.context = context;
            this.pending = pending;
        }

        @Override
        public void run() {
            try {
                refreshNow(context);
            } finally {
                pending.finish();
            }
        }
    }
}
