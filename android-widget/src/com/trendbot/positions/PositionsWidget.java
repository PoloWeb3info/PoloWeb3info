package com.trendbot.positions;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

public class PositionsWidget extends AppWidgetProvider {
    static final String ACTION_REFRESH = "com.trendbot.positions.REFRESH";
    private static final String PREFS = "positions_widget";
    private static final String KEY = "widget_key";
    private static final int[] LINES = {
        R.id.line1, R.id.line2, R.id.line3, R.id.line4,
        R.id.line5, R.id.line6, R.id.line7, R.id.line8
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
        if (ACTION_REFRESH.equals(action) || Intent.ACTION_BOOT_COMPLETED.equals(action)) {
            schedule(context);
            refresh(context);
        }
    }

    private void schedule(Context context) {
        RefreshService.start(context);
        AlarmManager alarms = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        Intent intent = new Intent(context, PositionsWidget.class);
        intent.setAction(ACTION_REFRESH);
        PendingIntent pending = PendingIntent.getBroadcast(
            context, 7, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        alarms.setRepeating(AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + 60_000, 60_000, pending);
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
        new Thread(() -> {
            try {
                refreshNow(context);
            } finally {
                pending.finish();
            }
        }).start();
    }

    static void refreshNow(Context context) {
        String textKey = key(context);
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.widget);
        Intent open = new Intent(context, SetupActivity.class);
        PendingIntent tap = PendingIntent.getActivity(
            context, 1, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        views.setOnClickPendingIntent(R.id.widget_root, tap);
        if (textKey.isEmpty()) {
            views.setTextViewText(R.id.total, "Open PnL");
            views.setTextViewText(R.id.meta, "Open Positions and log in");
            clearLines(views);
        } else {
            try {
                JSONObject data = fetch(textKey);
                paint(views, data);
            } catch (Exception exc) {
                views.setTextViewText(R.id.total, "Open PnL");
                views.setTextViewText(R.id.meta, "Login expired. Open Positions and log in.");
                clearLines(views);
            }
        }
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        int[] ids = manager.getAppWidgetIds(new ComponentName(context, PositionsWidget.class));
        manager.updateAppWidget(ids, views);
    }

    static JSONObject fetch(String key) throws Exception {
        String url = "http://165.245.183.179/api/widget?key=" + URLEncoder.encode(key, "UTF-8");
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(8000);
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
        views.setTextViewText(R.id.total, "Open PnL  " + money(pnl));
        views.setTextColor(R.id.total, pnl >= 0 ? 0xFF3DD68C : 0xFFFF6B7A);
        JSONArray rows = data.optJSONArray("positions");
        int count = rows == null ? 0 : rows.length();
        views.setTextViewText(R.id.meta, count + " open · every 2s");
        clearLines(views);
        for (int i = 0; i < LINES.length && i < count; i++) {
            JSONObject row = rows.getJSONObject(i);
            double rowPnl = row.optDouble("pnl", 0);
            String symbol = row.optString("symbol", "").replace("USDT", "");
            String side = row.optString("side", "");
            views.setTextViewText(LINES[i], symbol + "  " + side + "   " + money(rowPnl));
            views.setTextColor(LINES[i], rowPnl >= 0 ? 0xFF3DD68C : 0xFFFF6B7A);
        }
        if (count > LINES.length) {
            views.setTextViewText(LINES[LINES.length - 1], "+" + (count - LINES.length + 1) + " more");
        }
    }

    private static void clearLines(RemoteViews views) {
        for (int id : LINES) views.setTextViewText(id, "");
    }

    static String money(double value) {
        String sign = value > 0 ? "+" : value < 0 ? "-" : "";
        return sign + "$" + String.format(Locale.US, "%.3f", Math.abs(value));
    }
}
