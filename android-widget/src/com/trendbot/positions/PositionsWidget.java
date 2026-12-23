package com.trendbot.positions;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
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
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;

public class PositionsWidget extends AppWidgetProvider {
    static final String ACTION_REFRESH = "com.trendbot.positions.REFRESH";
    static final String ACTION_MANUAL = "com.trendbot.positions.MANUAL";
    static final String ACTION_TAB = "com.trendbot.positions.TAB";
    static final String ACTION_CLOSE = "com.trendbot.positions.CLOSE";
    static final String TAB_LIVE = "live";
    static final String TAB_OPEN = "open";
    static final String TAB_HIST = "history";
    private static final String PREFS = "positions_widget";
    private static final String KEY = "widget_key";
    private static final String TAB = "widget_tab";
    private static final String PENDING = "pending_close";
    private static final String PENDING_AT = "pending_close_at";
    private static final double ALERT = 0.10;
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
    private static final int[] CLOSES = {
        R.id.close1, R.id.close2, R.id.close3, R.id.close4, R.id.close5, R.id.close6, R.id.close7, R.id.close8
    };

    static String key(Context context) {
        return prefs(context).getString(KEY, "");
    }

    static void saveKey(Context context, String key) {
        prefs(context).edit().putString(KEY, key).apply();
    }

    static String tab(Context context) {
        String value = prefs(context).getString(TAB, TAB_LIVE);
        if (TAB_OPEN.equals(value) || TAB_HIST.equals(value)) return value;
        return TAB_LIVE;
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
        } else if (ACTION_TAB.equals(action)) {
            String next = intent.getStringExtra("tab");
            if (TAB_LIVE.equals(next) || TAB_OPEN.equals(next) || TAB_HIST.equals(next)) {
                prefs(context).edit().putString(TAB, next).remove(PENDING).apply();
            }
            refresh(context);
        } else if (ACTION_CLOSE.equals(action)) {
            String symbol = intent.getStringExtra("symbol");
            handleClose(context, symbol);
        } else if (ACTION_REFRESH.equals(action) || Intent.ACTION_BOOT_COMPLETED.equals(action)) {
            schedule(context);
            refresh(context);
        }
    }

    private void handleClose(Context context, String symbol) {
        if (symbol == null || symbol.isEmpty()) return;
        SharedPreferences store = prefs(context);
        String pending = store.getString(PENDING, "");
        long at = store.getLong(PENDING_AT, 0);
        long now = System.currentTimeMillis();
        if (!symbol.equals(pending) || now - at > 8000) {
            store.edit().putString(PENDING, symbol).putLong(PENDING_AT, now).apply();
            refresh(context);
            return;
        }
        store.edit().remove(PENDING).apply();
        final PendingResult pendingResult = goAsync();
        new Thread(new CloseTask(context, symbol, pendingResult)).start();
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
                JSONObject data = fetch(textKey);
                paint(context, views, data);
                notifyMoves(context, data);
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
        String current = tab(context);
        views.setTextViewText(R.id.title, titleFor(current));
        paintTab(views, R.id.tab_live, TAB_LIVE.equals(current));
        paintTab(views, R.id.tab_open, TAB_OPEN.equals(current));
        paintTab(views, R.id.tab_hist, TAB_HIST.equals(current));
        views.setOnClickPendingIntent(R.id.tab_live, tabIntent(context, TAB_LIVE, 11));
        views.setOnClickPendingIntent(R.id.tab_open, tabIntent(context, TAB_OPEN, 12));
        views.setOnClickPendingIntent(R.id.tab_hist, tabIntent(context, TAB_HIST, 13));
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

    private static void paintTab(RemoteViews views, int id, boolean active) {
        views.setTextColor(id, active ? 0xFF06101F : 0xFFE8EEFC);
        views.setInt(id, "setBackgroundColor", active ? 0xFF6EA8FF : 0xFF1B2740);
    }

    private static PendingIntent tabIntent(Context context, String tab, int code) {
        Intent intent = new Intent(context, PositionsWidget.class);
        intent.setAction(ACTION_TAB);
        intent.putExtra("tab", tab);
        return PendingIntent.getBroadcast(
            context, code, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
    }

    private static String titleFor(String tab) {
        if (TAB_OPEN.equals(tab)) return "Open Position";
        if (TAB_HIST.equals(tab)) return "History";
        return "Live Trade";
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

    static void closeSymbol(String key, String symbol) throws Exception {
        String url = "http://165.245.183.179/api/widget/close?key=" + URLEncoder.encode(key, "UTF-8");
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(15000);
        conn.setDoOutput(true);
        conn.setRequestMethod("POST");
        conn.setRequestProperty("Content-Type", "application/json");
        byte[] body = ("{\"symbol\":\"" + symbol + "\"}").getBytes(StandardCharsets.UTF_8);
        try (OutputStream out = conn.getOutputStream()) {
            out.write(body);
        }
        int code = conn.getResponseCode();
        conn.disconnect();
        if (code != 200) throw new RuntimeException("close http " + code);
    }

    private static void paint(Context context, RemoteViews views, JSONObject data) throws Exception {
        String current = tab(context);
        double pnl = data.optDouble("pnl", 0);
        views.setTextViewText(R.id.total, money(pnl));
        views.setTextColor(R.id.total, pnl >= 0 ? 0xFF3DD68C : 0xFFFF6B7A);
        JSONArray rows = TAB_HIST.equals(current) ? data.optJSONArray("history") : data.optJSONArray("positions");
        int count = rows == null ? 0 : rows.length();
        String stamp = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
        String pending = prefs(context).getString(PENDING, "");
        clearRows(views);
        int shown = Math.min(ROWS.length, count);
        for (int i = 0; i < shown; i++) {
            JSONObject row = rows.getJSONObject(i);
            double rowPnl = row.optDouble("pnl", 0);
            String side = row.optString("side", "");
            String symbol = row.optString("symbol", "");
            views.setViewVisibility(ROWS[i], View.VISIBLE);
            views.setTextViewText(SYMBOLS[i], symbol.replace("USDT", ""));
            views.setTextViewText(SIDES[i], TAB_HIST.equals(current) ? row.optString("why", side) : side);
            views.setTextColor(SIDES[i], "LONG".equals(side) ? 0xFF3DD68C : 0xFFFF6B7A);
            views.setTextViewText(PNLS[i], money(rowPnl));
            views.setTextColor(PNLS[i], rowPnl >= 0 ? 0xFF3DD68C : 0xFFFF6B7A);
            if (TAB_OPEN.equals(current)) {
                views.setViewVisibility(CLOSES[i], View.VISIBLE);
                views.setTextViewText(CLOSES[i], symbol.equals(pending) ? "Sure?" : "Close");
                views.setOnClickPendingIntent(CLOSES[i], closeIntent(context, symbol, 20 + i));
            } else {
                views.setViewVisibility(CLOSES[i], View.GONE);
            }
        }
        if (TAB_HIST.equals(current)) {
            views.setTextViewText(R.id.meta, count == 0 ? "No closed trade  ·  " + stamp : "Last trades  ·  " + stamp);
        } else if (count == 0) {
            views.setTextViewText(R.id.meta, "No open pairs  ·  " + stamp);
        } else if (count > ROWS.length) {
            views.setTextViewText(R.id.meta, count + " open  ·  +" + (count - ROWS.length) + " more  ·  " + stamp);
        } else if (TAB_OPEN.equals(current)) {
            views.setTextViewText(R.id.meta, "Tap Close, then Sure?  ·  " + stamp);
        } else {
            views.setTextViewText(R.id.meta, count + " open  ·  " + stamp);
        }
    }

    static void notifyMoves(Context context, JSONObject data) throws Exception {
        JSONArray rows = data.optJSONArray("positions");
        SharedPreferences store = prefs(context);
        Set<String> live = new HashSet<>();
        int count = rows == null ? 0 : rows.length();
        for (int i = 0; i < count; i++) {
            JSONObject row = rows.getJSONObject(i);
            String symbol = row.optString("symbol", "");
            if (symbol.isEmpty()) continue;
            live.add(symbol);
            double pnl = row.optDouble("pnl", 0);
            String profitKey = "profit_" + symbol;
            String lossKey = "loss_" + symbol;
            if (pnl >= ALERT) {
                if (!store.getBoolean(profitKey, false) && alert(context, symbol, row.optString("side", ""), pnl, true)) {
                    store.edit().putBoolean(profitKey, true).putBoolean(lossKey, false).apply();
                }
            } else if (pnl <= -ALERT) {
                if (!store.getBoolean(lossKey, false) && alert(context, symbol, row.optString("side", ""), pnl, false)) {
                    store.edit().putBoolean(lossKey, true).putBoolean(profitKey, false).apply();
                }
            } else {
                store.edit().putBoolean(profitKey, false).putBoolean(lossKey, false).apply();
            }
        }
        SharedPreferences.Editor editor = store.edit();
        for (String name : store.getAll().keySet()) {
            if ((name.startsWith("profit_") || name.startsWith("loss_")) && !live.contains(name.substring(name.indexOf('_') + 1))) {
                editor.remove(name);
            }
        }
        editor.apply();
    }

    private static boolean alert(Context context, String symbol, String side, double pnl, boolean profit) {
        if (Build.VERSION.SDK_INT >= 33
            && context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        NotificationManager notes = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (notes == null) return false;
        if (Build.VERSION.SDK_INT >= 24 && !notes.areNotificationsEnabled()) return false;
        String channel = "pnl_alert";
        if (Build.VERSION.SDK_INT >= 26 && notes.getNotificationChannel(channel) == null) {
            NotificationChannel created = new NotificationChannel(channel, "Profit and loss alerts", NotificationManager.IMPORTANCE_HIGH);
            created.enableVibration(true);
            notes.createNotificationChannel(created);
        }
        Intent open = new Intent(context, SetupActivity.class);
        PendingIntent tap = PendingIntent.getActivity(
            context, symbol.hashCode(), open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
        String title = symbol.replace("USDT", "") + " " + side + (profit ? " profit" : " loss");
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
            ? new Notification.Builder(context, channel)
            : new Notification.Builder(context);
        Notification note = builder
            .setContentTitle(title)
            .setContentText(money(pnl))
            .setSmallIcon(android.R.drawable.stat_notify_more)
            .setContentIntent(tap)
            .setAutoCancel(true)
            .build();
        notes.notify(Math.abs(symbol.hashCode()), note);
        return true;
    }

    private static PendingIntent closeIntent(Context context, String symbol, int code) {
        Intent intent = new Intent(context, PositionsWidget.class);
        intent.setAction(ACTION_CLOSE);
        intent.putExtra("symbol", symbol);
        intent.setData(android.net.Uri.parse("trendbot://close/" + symbol));
        return PendingIntent.getBroadcast(
            context, code, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
    }

    private static void clearRows(RemoteViews views) {
        for (int i = 0; i < ROWS.length; i++) {
            views.setViewVisibility(ROWS[i], View.GONE);
            views.setViewVisibility(CLOSES[i], View.GONE);
        }
    }

    static String money(double value) {
        String sign = value > 0 ? "+" : value < 0 ? "-" : "";
        return sign + "$" + String.format(Locale.US, "%.3f", Math.abs(value));
    }

    private static final class CloseTask implements Runnable {
        private final Context context;
        private final String symbol;
        private final PendingResult pending;

        CloseTask(Context context, String symbol, PendingResult pending) {
            this.context = context;
            this.symbol = symbol;
            this.pending = pending;
        }

        @Override
        public void run() {
            try {
                closeSymbol(key(context), symbol);
            } catch (Exception ignored) {
            }
            try {
                refreshNow(context);
            } finally {
                pending.finish();
            }
        }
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
