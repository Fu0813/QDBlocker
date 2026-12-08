package com.haoyang.qdblocker;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** User-initiated control of the app-scoped PCAPdroid session. */
public final class CaptureControlActivity extends Activity {
    private static final int STATUS = 101, STATUS_FOR_START = 102, START = 103, STOP = 104, STOP_TO_RESTART = 105;
    private static final long PLUGIN_TIMEOUT_MS = 20_000;
    private static final String PCAPDROID = "com.emanuelef.remote_capture";
    private static final String READER = "com.qidian.QDReader";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable checkReady = this::checkPluginReady;
    private TextView status;
    private Button start, check, stop;
    private long previousScriptStarts, readyDeadline;
    private boolean waitingForSwitch, waitingForRestart;
    private boolean resumed;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        PhoneBridge.initialize(this);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(40, 120, 40, 48);
        status = new TextView(this);
        status.setTextSize(17);
        page.addView(status);
        start = button(page, "一键启动并打开起点", this::beginStart);
        check = button(page, "检查转发状态", () -> command(STATUS));
        stop = button(page, "停止 PCAPdroid 转发", () -> command(STOP));
        button(page, "插件设置与脚本", () -> startActivity(new Intent(this, PhoneSetupActivity.class)));
        ScrollView scroll = new ScrollView(this);
        scroll.addView(page);
        setContentView(scroll);

        if (state != null) {
            previousScriptStarts = state.getLong("previousStarts");
            readyDeadline = state.getLong("deadline");
            status.setText(state.getString("message", ""));
            setBusy(state.getBoolean("busy"));
            if (state.getBoolean("confirmSwitch")) confirmSwitch();
            if (state.getBoolean("confirmRestart")) confirmRestart();
        } else {
            String action = getIntent().getStringExtra("action");
            if ("start_reader".equals(action)) beginStart();
            else if ("stop".equals(action)) command(STOP);
            else command(STATUS);
        }
    }

    private Button button(LinearLayout page, String title, Runnable action) {
        Button button = new Button(this);
        button.setText(title);
        button.setOnClickListener(v -> action.run());
        page.addView(button);
        return button;
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.putLong("previousStarts", previousScriptStarts);
        out.putLong("deadline", readyDeadline);
        out.putString("message", status.getText().toString());
        out.putBoolean("busy", !start.isEnabled());
        out.putBoolean("confirmSwitch", waitingForSwitch);
        out.putBoolean("confirmRestart", waitingForRestart);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (readyDeadline != 0) checkPluginReady();
    }

    @Override protected void onPause() {
        resumed = false;
        handler.removeCallbacks(checkReady);
        super.onPause();
    }

    private void setBusy(boolean busy) {
        start.setEnabled(!busy);
        check.setEnabled(!busy);
        stop.setEnabled(!busy);
    }

    private void beginStart() {
        if (!PhoneBridge.isOfficial(this)) {
            status.setText("请先安装官方 PCAPdroid mitm，并在插件设置中完成证书与脚本配置。");
            return;
        }
        if (!ProbeStore.prefs(this).getBoolean("network_enabled", true)) {
            status.setText("请先返回首页打开“启用黑名单过滤”。");
            return;
        }
        command(STATUS_FOR_START);
    }

    private void command(int request) {
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setClassName(PCAPDROID, PCAPDROID + ".activities.CaptureCtrl");
        boolean stopping = request == STOP || request == STOP_TO_RESTART;
        intent.putExtra("action", request == START ? "start" : stopping ? "stop" : "get_status");
        if (request == START) {
            previousScriptStarts = ProbeStore.prefs(this).getLong("script_starts", 0);
            intent.putExtra("broadcast_receiver", CaptureStoppedReceiver.class.getName());
            intent.putExtra("pcap_dump_mode", "none");
            intent.putExtra("app_filter", "com.qidian.QDReader");
            intent.putExtra("root_capture", "false");
            intent.putExtra("socks5_enabled", "false");
            intent.putExtra("tls_decryption", "true");
            intent.putExtra("full_payload", "true");
            intent.putExtra("decryption_rules", "[{\"type\":\"APP\",\"value\":\"com.qidian.QDReader\"}]");
            intent.putExtra("mitmproxy_opts", "--allow-hosts ^druidv6\\.if\\.qidian\\.com(:[0-9]+)?$ --set connection_strategy=eager");
            intent.putExtra("ip_mode", "both");
            intent.putExtra("block_quic", "always");
            intent.putExtra("auto_block_private_dns", "false");
        }
        setBusy(true);
        status.setText(request == START ? "正在启动手机屏蔽…" : stopping ? "正在停止转发…" : "正在查询 PCAPdroid…");
        try {
            startActivityForResult(intent, request);
        } catch (ActivityNotFoundException | SecurityException error) {
            setBusy(false);
            status.setText("无法打开 PCAPdroid 控制界面，请确认已安装并启用官方 PCAPdroid。");
        }
    }

    private boolean hasVisibleVpn() {
        ConnectivityManager manager = getSystemService(ConnectivityManager.class);
        for (Network network : manager.getAllNetworks()) {
            NetworkCapabilities capabilities = manager.getNetworkCapabilities(network);
            if (capabilities != null && capabilities.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return true;
        }
        return false;
    }

    private void confirmSwitch() {
        waitingForSwitch = true;
        new AlertDialog.Builder(this)
                .setTitle("切换到起点屏蔽？")
                .setMessage("检测到其他 VPN 正在运行。启动 PCAPdroid 会断开当前 VPN。也可以取消，关闭 Clash 后再一键启动。")
                .setPositiveButton("切换 VPN", (dialog, which) -> {
                    waitingForSwitch = false;
                    command(START);
                })
                .setNegativeButton("取消", (dialog, which) -> cancelSwitch())
                .setOnCancelListener(dialog -> cancelSwitch())
                .show();
    }

    private void cancelSwitch() {
        waitingForSwitch = false;
        status.setText("已取消启动。");
        setBusy(false);
    }

    private void confirmRestart() {
        waitingForRestart = true;
        status.setText("PCAPdroid 正在运行，当前脚本状态待确认。");
        new AlertDialog.Builder(this)
                .setTitle("按屏蔽配置重启？")
                .setMessage("当前转发可能由其他方式启动，或脚本已一段时间没有通信。重启会结束当前 PCAPdroid 转发，并重新加载过滤脚本。")
                .setPositiveButton("按屏蔽配置重启", (dialog, which) -> {
                    waitingForRestart = false;
                    command(STOP_TO_RESTART);
                })
                .setNeutralButton("直接打开起点", (dialog, which) -> {
                    waitingForRestart = false;
                    openReader();
                })
                .setNegativeButton("取消", (dialog, which) -> waitingForRestart = false)
                .setOnCancelListener(dialog -> waitingForRestart = false)
                .show();
    }

    private int bootCount() {
        return Settings.Global.getInt(getContentResolver(), Settings.Global.BOOT_COUNT, -1);
    }

    private boolean hasRecentSession() {
        SharedPreferences prefs = ProbeStore.prefs(this);
        return CaptureSession.canReuse(bootCount(), prefs.getInt("verified_boot", -1),
                prefs.getLong("script_starts", 0), prefs.getLong("verified_starts", 0),
                prefs.getLong("script_contact_elapsed", 0), SystemClock.elapsedRealtime());
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        setBusy(false);
        if (result != RESULT_OK) {
            status.setText("操作未完成。请检查 PCAPdroid 控制权限和系统 VPN 授权后重试。");
            return;
        }
        if (request == STATUS || request == STATUS_FOR_START) {
            if (data == null || !data.hasExtra("running")) {
                status.setText("PCAPdroid 未返回运行状态。");
                return;
            }
            boolean running = data.getBooleanExtra("running", false);
            if (!running && request == STATUS_FOR_START) {
                if (hasVisibleVpn()) confirmSwitch();
                else command(START);
            } else if (running && request == STATUS_FOR_START) {
                if (hasRecentSession()) {
                    showResult("PCAPdroid 正在运行，过滤脚本最近已通信。");
                    openReader();
                } else confirmRestart();
            } else {
                String details = running ? "PCAPdroid 正在运行。请在起点刷新页面，回到首页查看插件通信时间。"
                        : hasVisibleVpn() ? "PCAPdroid 已停止，其他 VPN 正在运行。关闭它后可重新启动屏蔽。"
                        : "PCAPdroid 已停止。点一键启动可恢复屏蔽。";
                status.setText(details);
            }
        } else if (request == START) {
            readyDeadline = SystemClock.elapsedRealtime() + PLUGIN_TIMEOUT_MS;
            setBusy(true);
            status.setText("正在等待手机上的过滤脚本就绪…");
            if (resumed) checkPluginReady();
        } else if (request == STOP || request == STOP_TO_RESTART) {
            ProbeStore.prefs(this).edit().remove("verified_starts").apply();
            if (request == STOP) showResult("PCAPdroid 转发已停止。");
            else if (hasVisibleVpn()) confirmSwitch();
            else command(START);
        }
    }

    private void checkPluginReady() {
        long starts = ProbeStore.prefs(this).getLong("script_starts", 0);
        if (starts > previousScriptStarts) {
            readyDeadline = 0;
            setBusy(false);
            showResult("过滤脚本已就绪。");
            ProbeStore.prefs(this).edit().putInt("verified_boot", bootCount()).putLong("verified_starts", starts).apply();
            openReader();
        } else if (SystemClock.elapsedRealtime() >= readyDeadline) {
            readyDeadline = 0;
            setBusy(false);
            status.setText("启动请求已发送，尚未收到插件就绪信号。请确认已安装本地证书，且 mitm 的 Addons 已启用 QDBlocker.py，然后停止转发并重新启动。");
        } else {
            handler.postDelayed(checkReady, 300);
        }
    }

    private void showResult(String message) {
        status.setText(message);
        ProbeStore.append(this, "CAPTURE_CONTROL " + message);
    }

    private void openReader() {
        Intent intent = getPackageManager().getLaunchIntentForPackage(READER);
        if (intent == null) {
            status.append("\n未检测到起点读书。");
            return;
        }
        try {
            Toast.makeText(this, status.getText(), Toast.LENGTH_SHORT).show();
            startActivity(intent);
            finish();
        } catch (ActivityNotFoundException | SecurityException error) {
            status.append("\n请从桌面打开起点读书。");
        }
    }
}
