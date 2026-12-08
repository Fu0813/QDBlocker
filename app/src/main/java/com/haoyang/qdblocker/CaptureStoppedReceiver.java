package com.haoyang.qdblocker;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** A stopped notification can only discard a prior observation; it never starts capture. */
public final class CaptureStoppedReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        if ("com.emanuelef.remote_capture.CaptureStatus".equals(intent.getAction())
                && !intent.getBooleanExtra("running", true)) {
            ProbeStore.prefs(context).edit().remove("verified_starts").apply();
        }
    }
}
