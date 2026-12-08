package com.haoyang.qdblocker;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.widget.*;
import java.io.InputStream;
import java.io.OutputStream;

/** System file picker exports code only; blacklist stays private in QDBlocker. */
public final class PhoneSetupActivity extends Activity {
    private static final int EXPORT = 301, UPDATE = 302;
    private static final String SCRIPT_NAME = "QDBlocker.py";
    private TextView status;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        PhoneBridge.initialize(this);
        LinearLayout page = new LinearLayout(this); page.setOrientation(LinearLayout.VERTICAL); page.setPadding(40, 120, 40, 40);
        status = new TextView(this); status.setTextSize(17);
        status.setText("首次设置\n\n1. 安装官方 PCAPdroid 和 PCAPdroid mitm。\n2. 在 PCAPdroid 开启 TLS 解密并安装本地 CA。\n3. 将过滤脚本导出到 Documents/QDBlocker 文件夹。\n4. 在 mitm 的 Addons 中选择该文件夹，刷新并开启 QDBlocker.py。\n5. 回到首页点“一键启动并打开起点”，按提示确认 PCAPdroid 控制权限和系统 VPN 授权。此后插件会随 PCAPdroid 启动。"); page.addView(status);
        Button export = new Button(this); export.setText("导出 QDBlocker.py"); page.addView(export);
        export.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType("text/x-python").putExtra(Intent.EXTRA_TITLE, SCRIPT_NAME), EXPORT));
        Button update = new Button(this); update.setText("更新已有 QDBlocker.py"); page.addView(update);
        update.setOnClickListener(v -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION), UPDATE));
        Button plugin = new Button(this); plugin.setText("打开解密插件"); page.addView(plugin);
        plugin.setOnClickListener(v -> open("com.pcapdroid.mitm"));
        Button capture = new Button(this); capture.setText("打开 PCAPdroid"); page.addView(capture);
        capture.setOnClickListener(v -> open("com.emanuelef.remote_capture"));
        ScrollView scroll = new ScrollView(this); scroll.addView(page); setContentView(scroll);
    }
    private void open(String name) {
        Intent intent = getPackageManager().getLaunchIntentForPackage(name);
        if (intent != null) startActivity(intent); else Toast.makeText(this, "请先安装官方应用", Toast.LENGTH_SHORT).show();
    }
    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if ((requestCode != EXPORT && requestCode != UPDATE) || resultCode != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        try (Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c == null || !c.moveToFirst() || !SCRIPT_NAME.equals(c.getString(0))) {
                status.setText("请选择插件目录中名为 QDBlocker.py 的文件。目录中已有脚本时，请使用“更新已有 QDBlocker.py”。");
                return;
            }
        } catch (RuntimeException error) {
            status.setText("无法确认文件名，请重新选择插件目录中的 QDBlocker.py。");
            return;
        }
        try (InputStream input = getAssets().open(SCRIPT_NAME); OutputStream output = getContentResolver().openOutputStream(uri, "wt")) {
            if (output == null) throw new java.io.IOException();
            byte[] buffer = new byte[8192]; int count;
            while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
        } catch (Exception error) {
            status.setText("脚本未写入完成，请重新选择可写的 QDBlocker.py 后重试。");
            return;
        }
        status.setText(requestCode == UPDATE ? "脚本已更新。停止 PCAPdroid 转发，然后在首页点“一键启动并打开起点”以加载新版本。"
                : "脚本已导出。请在 PCAPdroid mitm 的 Addons 中选择所在文件夹，刷新并启用 QDBlocker.py。");
    }
}
