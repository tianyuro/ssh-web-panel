package com.dafeiyussh.opspanel;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.TextUtils;
import android.util.Log;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebChromeClient.FileChooserParams;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;
import android.widget.ProgressBar;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends Activity {
    private static final String TAG = "DafeiyuSSH";
    private static final int FILE_CHOOSER_REQUEST = 1001;
    private static final Object SERVER_LOCK = new Object();
    private static volatile int localPort = -1;
    private static volatile boolean serverStarting = false;

    private static final String LOADING_HTML =
            "<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>" +
            "<style>html,body{margin:0;height:100%;background:#0b0d14;color:#e8ebf2;font-family:sans-serif}" +
            "body{display:flex;align-items:center;justify-content:center}" +
            ".box{text-align:center}.title{font-size:24px;font-weight:700}" +
            ".sub{margin-top:10px;color:#8a91a6;font-size:14px}</style></head>" +
            "<body><div class='box'><div class='title'>大肥鱼ssh</div>" +
            "<div class='sub'>正在启动本地服务…</div></div></body></html>";

    private WebView webView;
    private ProgressBar progressBar;
    private ValueCallback<Uri[]> filePathCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#0b0d14"));
        getWindow().setNavigationBarColor(Color.parseColor("#0b0d14"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0b0d14"));
        int progressHeight = Math.max(3, (int) (3 * getResources().getDisplayMetrics().density));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgressTintList(ColorStateList.valueOf(Color.parseColor("#7c5cff")));
        root.addView(progressBar, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, progressHeight));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0b0d14"));
        root.addView(webView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);

        CookieManager cookieManager = CookieManager.getInstance();
        cookieManager.setAcceptCookie(true);
        cookieManager.setAcceptThirdPartyCookies(webView, true);

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                progressBar.setVisibility(View.VISIBLE);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                progressBar.setVisibility(View.GONE);
                if (url != null && url.startsWith("http://127.0.0.1:")) {
                    view.clearHistory();
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                progressBar.setProgress(newProgress);
                progressBar.setVisibility(newProgress >= 100 ? View.GONE : View.VISIBLE);
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                if (params != null && params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
                    intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                }
                try {
                    startActivityForResult(Intent.createChooser(intent, "选择文件"), FILE_CHOOSER_REQUEST);
                } catch (Exception e) {
                    filePathCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });

        webView.loadDataWithBaseURL(null, LOADING_HTML, "text/html", "utf-8", null);
        startLocalPanel();
    }

    private void loadLocalPanel(int port) {
        if (webView == null) return;
        webView.loadUrl("http://127.0.0.1:" + port + "/?local=1");
    }

    private void startLocalPanel() {
        if (localPort > 0) {
            loadLocalPanel(localPort);
            return;
        }
        synchronized (SERVER_LOCK) {
            if (serverStarting) return;
            serverStarting = true;
        }
        new Thread(() -> {
            try {
                if (!Python.isStarted()) {
                    Python.start(new AndroidPlatform(getApplicationContext()));
                }
                PyObject module = Python.getInstance().getModule("local_runner");
                PyObject result = module.callAttr("start_thread", getFilesDir().getAbsolutePath());
                int port = result.toInt();
                localPort = port;
                runOnUiThread(() -> loadLocalPanel(port));
            } catch (Throwable error) {
                Log.e(TAG, "Failed to start local panel", error);
                final String trace = Log.getStackTraceString(error);
                runOnUiThread(() -> {
                    if (webView == null) return;
                    progressBar.setVisibility(View.GONE);
                    String html = "<!DOCTYPE html><html><head><meta charset='utf-8'>" +
                            "<meta name='viewport' content='width=device-width,initial-scale=1'></head>" +
                            "<body style='background:#0b0d14;color:#e8ebf2;font-family:sans-serif;padding:24px'>" +
                            "<h2>本地服务启动失败</h2><pre style='white-space:pre-wrap;color:#ffb020'>" +
                            TextUtils.htmlEncode(trace) + "</pre></body></html>";
                    webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
                });
            } finally {
                serverStarting = false;
            }
        }, "dafeiyu-local-panel-start").start();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == FILE_CHOOSER_REQUEST) {
            if (filePathCallback == null) {
                super.onActivityResult(requestCode, resultCode, data);
                return;
            }
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                ClipData clipData = data.getClipData();
                if (clipData != null && clipData.getItemCount() > 0) {
                    results = new Uri[clipData.getItemCount()];
                    for (int i = 0; i < clipData.getItemCount(); i++) {
                        results[i] = clipData.getItemAt(i).getUri();
                    }
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.loadUrl("about:blank");
            webView.stopLoading();
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
