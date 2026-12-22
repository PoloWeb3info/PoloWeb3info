package com.trendbot.positions;

import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;

public class SetupActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_setup);
        EditText key = findViewById(R.id.key);
        TextView status = findViewById(R.id.status);
        key.setText(PositionsWidget.key(this));
        Button save = findViewById(R.id.save);
        save.setOnClickListener(v -> {
            PositionsWidget.saveKey(this, key.getText().toString().trim());
            status.setText("Saved. Refreshing widget…");
            Intent refresh = new Intent(this, PositionsWidget.class);
            refresh.setAction(PositionsWidget.ACTION_REFRESH);
            sendBroadcast(refresh);
            AppWidgetManager manager = AppWidgetManager.getInstance(this);
            int[] ids = manager.getAppWidgetIds(new ComponentName(this, PositionsWidget.class));
            status.setText(ids.length == 0
                ? "Key saved. Long-press the home screen, open Widgets, and add Positions."
                : "Key saved. Widget refresh started.");
        });
    }
}
