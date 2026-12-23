package com.trendbot.positions;

import android.Manifest;
import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

public class SetupActivity extends Activity {
    private int widgetId = AppWidgetManager.INVALID_APPWIDGET_ID;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_setup);
        EditText user = findViewById(R.id.user);
        EditText pass = findViewById(R.id.pass);
        TextView status = findViewById(R.id.status);
        TextView positions = findViewById(R.id.positions);
        Button save = findViewById(R.id.save);
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, 9);
        }
        widgetId = getIntent().getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
        if (widgetId != AppWidgetManager.INVALID_APPWIDGET_ID) setResult(RESULT_CANCELED);
        if (!PositionsWidget.key(this).isEmpty()) {
            status.setText("App 1.5. Allow notifications so a pair can alert at +$0.10 or -$0.10.");
            RefreshService.start(this);
            loadPositions(status, positions);
            if (widgetId != AppWidgetManager.INVALID_APPWIDGET_ID) {
                finishConfigure();
            } else {
                askUnrestrictedBattery();
            }
        }
        save.setOnClickListener(v -> {
            status.setText("Logging in…");
            positions.setText("");
            new Thread(() -> {
                try {
                    String token = login(user.getText().toString().trim(), pass.getText().toString());
                    String key = widgetKey(token);
                    PositionsWidget.saveKey(this, key);
                    runOnUiThread(() -> {
                        pass.setText("");
                        status.setText("Logged in. Widget updates every 2 seconds.");
                        RefreshService.start(SetupActivity.this);
                        refreshWidget();
                        if (widgetId != AppWidgetManager.INVALID_APPWIDGET_ID) {
                            finishConfigure();
                        } else {
                            askUnrestrictedBattery();
                        }
                    });
                    loadPositions(status, positions);
                } catch (Exception exc) {
                    runOnUiThread(() -> status.setText("Login failed. Use the dashboard username and password."));
                }
            }).start();
        });
    }

    private void finishConfigure() {
        if (widgetId == AppWidgetManager.INVALID_APPWIDGET_ID) return;
        Intent result = new Intent();
        result.putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId);
        setResult(RESULT_OK, result);
        finish();
    }

    private void askUnrestrictedBattery() {
        if (Build.VERSION.SDK_INT < 23) return;
        PowerManager power = (PowerManager) getSystemService(POWER_SERVICE);
        if (power != null && power.isIgnoringBatteryOptimizations(getPackageName())) return;
        try {
            Intent intent = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
            intent.setData(Uri.parse("package:" + getPackageName()));
            startActivity(intent);
        } catch (Exception ignored) {
        }
    }

    private void refreshWidget() {
        Intent refresh = new Intent(this, PositionsWidget.class);
        refresh.setAction(PositionsWidget.ACTION_REFRESH);
        sendBroadcast(refresh);
        AppWidgetManager manager = AppWidgetManager.getInstance(this);
        int[] ids = manager.getAppWidgetIds(new ComponentName(this, PositionsWidget.class));
        if (ids.length == 0) {
            TextView status = findViewById(R.id.status);
            status.setText("Logged in. Long-press the home screen, open Widgets, and add Positions.");
        }
    }

    private void loadPositions(TextView status, TextView positions) {
        new Thread(() -> {
            try {
                JSONObject data = PositionsWidget.fetch(PositionsWidget.key(this));
                StringBuilder text = new StringBuilder();
                text.append("Open PnL  ").append(PositionsWidget.money(data.optDouble("pnl", 0))).append("\n");
                JSONArray rows = data.optJSONArray("positions");
                int count = rows == null ? 0 : rows.length();
                text.append(count).append(" open\n");
                for (int i = 0; i < count; i++) {
                    JSONObject row = rows.getJSONObject(i);
                    text.append(row.optString("symbol", "").replace("USDT", ""))
                        .append("  ")
                        .append(row.optString("side", ""))
                        .append("   ")
                        .append(PositionsWidget.money(row.optDouble("pnl", 0)))
                        .append("\n");
                }
                runOnUiThread(() -> {
                    status.setText("Live positions");
                    positions.setText(text.toString());
                });
            } catch (Exception exc) {
                runOnUiThread(() -> status.setText("Could not load positions. Log in again."));
            }
        }).start();
    }

    private static String login(String user, String pass) throws Exception {
        JSONObject body = new JSONObject();
        body.put("username", user.isEmpty() ? "admin" : user);
        body.put("password", pass);
        JSONObject res = post("http://165.245.183.179/api/login", body.toString(), null);
        if (!res.optBoolean("ok")) throw new RuntimeException("login");
        return res.getString("token");
    }

    private static String widgetKey(String token) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL("http://165.245.183.179/api/widget-link").openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(8000);
        conn.setRequestProperty("X-Session-Token", token);
        try {
            JSONObject res = new JSONObject(read(conn));
            String key = res.optString("key", "");
            if (key.isEmpty()) throw new RuntimeException("key");
            return key;
        } finally {
            conn.disconnect();
        }
    }

    private static JSONObject post(String url, String json, String token) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(8000);
        conn.setDoOutput(true);
        conn.setRequestMethod("POST");
        conn.setRequestProperty("Content-Type", "application/json");
        if (token != null) conn.setRequestProperty("X-Session-Token", token);
        try (OutputStream out = conn.getOutputStream()) {
            out.write(json.getBytes(StandardCharsets.UTF_8));
        }
        try {
            return new JSONObject(read(conn));
        } finally {
            conn.disconnect();
        }
    }

    private static String read(HttpURLConnection conn) throws Exception {
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
            StringBuilder body = new StringBuilder();
            String line;
            while ((line = reader.readLine()) != null) body.append(line);
            return body.toString();
        }
    }
}
