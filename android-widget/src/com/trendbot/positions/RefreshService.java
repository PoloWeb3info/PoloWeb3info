package com.trendbot.positions;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;

import java.util.concurrent.atomic.AtomicBoolean;

public class RefreshService extends Service {
    private static final String CHANNEL = "widget_refresh";
    static final long EVERY_MS = 2000;
    final Handler handler = new Handler(Looper.getMainLooper());
    final AtomicBoolean busy = new AtomicBoolean(false);
    final Runnable tick = new Tick(this);
    private PowerManager.WakeLock wakeLock;

    static void start(Context context) {
        Intent intent = new Intent(context, RefreshService.class);
        try {
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent);
            else context.startService(intent);
        } catch (RuntimeException ignored) {
        }
    }

    static void stop(Context context) {
        context.stopService(new Intent(context, RefreshService.class));
    }

    @Override
    public void onCreate() {
        super.onCreate();
        startInForeground();
        PowerManager power = (PowerManager) getSystemService(POWER_SERVICE);
        if (power != null) {
            wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "positions:widget");
            wakeLock.setReferenceCounted(false);
            wakeLock.acquire();
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startInForeground();
        handler.removeCallbacks(tick);
        handler.post(tick);
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        handler.removeCallbacks(tick);
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    boolean hasWidget() {
        AppWidgetManager manager = AppWidgetManager.getInstance(this);
        int[] ids = manager.getAppWidgetIds(new ComponentName(this, PositionsWidget.class));
        return ids != null && ids.length > 0;
    }

    private void startInForeground() {
        NotificationManager notes = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26 && notes != null && notes.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel channel = new NotificationChannel(CHANNEL, "Positions widget", NotificationManager.IMPORTANCE_LOW);
            channel.setShowBadge(false);
            notes.createNotificationChannel(channel);
        }
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
            ? new Notification.Builder(this, CHANNEL)
            : new Notification.Builder(this);
        Notification note = builder
            .setContentTitle("Positions")
            .setContentText("Home widget updates every 2 seconds")
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setOngoing(true)
            .build();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(7, note, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(7, note);
        }
    }

    private static final class Tick implements Runnable {
        private final RefreshService service;

        Tick(RefreshService service) {
            this.service = service;
        }

        @Override
        public void run() {
            if (!service.hasWidget()) {
                service.stopSelf();
                return;
            }
            if (service.busy.compareAndSet(false, true)) {
                new Thread(new Fetch(service)).start();
            }
            service.handler.postDelayed(this, RefreshService.EVERY_MS);
        }
    }

    private static final class Fetch implements Runnable {
        private final RefreshService service;

        Fetch(RefreshService service) {
            this.service = service;
        }

        @Override
        public void run() {
            try {
                PositionsWidget.refreshNow(service);
            } catch (RuntimeException ignored) {
            } finally {
                service.busy.set(false);
            }
        }
    }
}
