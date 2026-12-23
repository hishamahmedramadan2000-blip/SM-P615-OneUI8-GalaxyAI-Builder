package com.wssyncmldm;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Schedules the lightweight Wi-Fi-only automatic Samsung update check after boot.
 */
public class UpdateBootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent != null && Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) {
            UpdateCheckService.schedulePeriodicCheck(context);
        }
    }
}
