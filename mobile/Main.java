package cn.xueji.mobile;

import android.app.*;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.*;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.nio.charset.StandardCharsets;

public class Main extends Activity {
    private static final int BG = 0xFFF3F5F4;
    private static final int TEAL = 0xFF184D41;
    private static final int INK = 0xFF182624;
    private static final int MUTED = 0xFF5D6D68;
    private static final int BORDER = 0xFFD5E0DC;

    private LinearLayout screen;
    private WebView web;
    private String origin;
    private View full;
    private WebChromeClient.CustomViewCallback callback;

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable roundRect(int fill, int radiusDp, int stroke) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dp(radiusDp));
        if (stroke != 0) d.setStroke(Math.max(1, dp(1)), stroke);
        return d;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            screen = new LinearLayout(this);
            screen.setOrientation(LinearLayout.VERTICAL);
            screen.setBackgroundColor(BG);
            screen.setOnApplyWindowInsetsListener((v, insets) -> {
                try {
                    if (Build.VERSION.SDK_INT >= 30) {
                        Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                        v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                    } else {
                        v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
                    }
                } catch (Throwable ignored) {
                }
                return insets;
            });
            setContentView(screen);
            screen.post(this::applyLightStatusBar);
            Uri link = getIntent() == null ? null : getIntent().getData();
            String address = link == null ? null : link.getQueryParameter("addr");
            String pin = link == null ? null : link.getQueryParameter("pin");
            connectForm(address, pin);
        } catch (Throwable t) {
            showCrash(t);
        }
    }

    private void applyLightStatusBar() {
        try {
            getWindow().setStatusBarColor(Color.WHITE);
            if (Build.VERSION.SDK_INT >= 30) {
                WindowInsetsController c = getWindow().getInsetsController();
                if (c != null) {
                    c.setSystemBarsAppearance(WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS,
                            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS);
                }
            } else {
                View decor = getWindow().peekDecorView();
                if (decor != null) decor.setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
            }
        } catch (Throwable ignored) {
        }
    }

    private void showCrash(Throwable t) {
        ScrollView sv = new ScrollView(this);
        TextView tv = new TextView(this);
        tv.setPadding(dp(16), dp(40), dp(16), dp(24));
        tv.setTextColor(Color.BLACK);
        tv.setTextIsSelectable(true);
        java.io.StringWriter sw = new java.io.StringWriter();
        t.printStackTrace(new java.io.PrintWriter(sw));
        tv.setText("启动异常：\n\n" + sw.toString());
        sv.addView(tv);
        setContentView(sv);
    }

    private TextView styledButton(LinearLayout parent, String label, boolean primary, Runnable action) {
        TextView b = new TextView(this);
        b.setText(label);
        b.setGravity(Gravity.CENTER);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(primary ? Color.WHITE : INK);
        b.setPadding(dp(16), dp(13), dp(16), dp(13));
        GradientDrawable bg = roundRect(primary ? TEAL : Color.WHITE, 14, primary ? 0 : BORDER);
        b.setBackground(new RippleDrawable(ColorStateList.valueOf(primary ? 0x33FFFFFF : 0x1F184D41), bg, null));
        b.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        parent.addView(b, lp);
        return b;
    }

    private void connectForm(String suggested, String pin) {
        screen.removeAllViews();
        if (web != null) { web.destroy(); web = null; }
        screen.setBackgroundColor(BG);

        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(22), dp(36), dp(22), dp(24));
        screen.addView(form, new LinearLayout.LayoutParams(-1, -1));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(22), dp(24), dp(22), dp(24));
        card.setBackground(roundRect(Color.WHITE, 20, 0xFFE3EAE7));
        form.addView(card, new LinearLayout.LayoutParams(-1, -2));

        TextView badge = new TextView(this);
        badge.setText("学迹 · 局域网伴侣");
        badge.setTextColor(TEAL);
        badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        badge.setTypeface(Typeface.DEFAULT_BOLD);
        badge.setPadding(dp(10), dp(4), dp(10), dp(4));
        badge.setBackground(roundRect(0xFFE4F4EF, 12, 0));
        card.addView(badge, new LinearLayout.LayoutParams(-2, -2));

        TextView title = new TextView(this);
        title.setText("连接学迹视频库");
        title.setTextColor(INK);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 24f);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(-1, -2);
        tlp.topMargin = dp(12);
        card.addView(title, tlp);

        TextView help = new TextView(this);
        help.setText(pin != null && pin.matches("[0-9]{8}")
                ? "已识别扫码地址与配对码，点击下方按钮立即连接。"
                : "在电脑上开启「安卓连接」，输入窗口中显示的局域网地址。");
        help.setTextColor(MUTED);
        help.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
        help.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams hlp = new LinearLayout.LayoutParams(-1, -2);
        hlp.topMargin = dp(6);
        card.addView(help, hlp);

        EditText addr = new EditText(this);
        addr.setSingleLine();
        addr.setHint("192.168.1.10:端口");
        addr.setHintTextColor(0xFF93A39E);
        addr.setTextColor(INK);
        addr.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
        addr.setPadding(dp(14), dp(12), dp(14), dp(12));
        addr.setBackground(roundRect(0xFFF6F9F8, 12, BORDER));
        addr.setText(suggested == null ? getPreferences(0).getString("address", "") : suggested);
        LinearLayout.LayoutParams alp = new LinearLayout.LayoutParams(-1, -2);
        alp.topMargin = dp(18);
        card.addView(addr, alp);

        styledButton(card, "连接电脑", true, () -> connect(addr.getText().toString().trim(), pin));
        styledButton(card, "查看手机已下载的视频", false,
                () -> startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)));
    }

    private void connect(String address, String pin) {
        if (!address.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}:[0-9]{1,5}")) {
            toast("请输入电脑窗口显示的 IP 地址和端口"); return;
        }
        String[] halves = address.split(":");
        String[] parts = halves[0].split("\\.");
        int a = Integer.parseInt(parts[0]), b = Integer.parseInt(parts[1]);
        int port = Integer.parseInt(halves[1]);
        if (!(a == 10 || a == 192 && b == 168 || a == 172 && b >= 16 && b <= 31 || a == 169 && b == 254)
            || b > 255 || Integer.parseInt(parts[2]) > 255 || Integer.parseInt(parts[3]) > 255 || port < 1 || port > 65535) {
            toast("请使用电脑的局域网地址"); return;
        }
        origin = "http://" + address;
        getPreferences(0).edit().putString("address", address).apply();
        screen.removeAllViews();

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setBackgroundColor(Color.WHITE);
        header.setPadding(dp(14), dp(8), dp(12), dp(8));

        TextView hostLabel = new TextView(this);
        hostLabel.setText("学迹  ·  " + address);
        hostLabel.setTextColor(MUTED);
        hostLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        hostLabel.setSingleLine();
        hostLabel.setEllipsize(TextUtils.TruncateAt.END);
        header.addView(hostLabel, new LinearLayout.LayoutParams(0, -2, 1f));

        TextView switchBtn = new TextView(this);
        switchBtn.setText("更换电脑");
        switchBtn.setTextColor(TEAL);
        switchBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        switchBtn.setTypeface(Typeface.DEFAULT_BOLD);
        switchBtn.setPadding(dp(11), dp(5), dp(11), dp(5));
        switchBtn.setBackground(new RippleDrawable(
                ColorStateList.valueOf(0x22184D41), roundRect(0xFFEAF4F1, 14, 0xFFC5DDD6), null));
        switchBtn.setOnClickListener(v -> connectForm(null, null));
        header.addView(switchBtn);
        screen.addView(header, new LinearLayout.LayoutParams(-1, -2));

        View line = new View(this);
        line.setBackgroundColor(0xFFE0E6E3);
        screen.addView(line, new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));

        web = new WebView(this);
        screen.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setMediaPlaybackRequiresUserGesture(false);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView w, WebResourceRequest req) {
                Uri uri = req.getUrl();
                if (!origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return true;
                if (req.isForMainFrame() && uri.getPath() != null && uri.getPath().matches("/play/[0-9]+")) {
                    Intent player = new Intent(Main.this, Player.class);
                    player.putExtra("url", origin + uri.getPath().replace("/play/", "/video/"));
                    player.putExtra("cookie", CookieManager.getInstance().getCookie(origin));
                    player.putExtra("queue", uri.getQueryParameter("queue"));
                    startActivityForResult(player, 4);
                    return true;
                }
                if (uri.getPath() != null && uri.getPath().matches("/download/[0-9]+")) {
                    download(uri); return true;
                }
                return false;
            }
            @Override public void onReceivedError(WebView w, WebResourceRequest req, WebResourceError error) {
                if (req.isForMainFrame()) toast("无法连接，请检查电脑共享、Wi-Fi 和防火墙。");
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onShowCustomView(View view, CustomViewCallback cb) {
                if (full != null) { cb.onCustomViewHidden(); return; }
                full = view; callback = cb;
                ((ViewGroup) getWindow().getDecorView()).addView(view, new ViewGroup.LayoutParams(-1, -1));
                view.setBackgroundColor(Color.BLACK);
                setWebFullscreen(true);
                setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
            }
            @Override public void onHideCustomView() { exitFull(); }
        });
        if (pin != null && pin.matches("[0-9]{8}"))
            web.postUrl(origin + "/pair", ("pin=" + pin).getBytes(StandardCharsets.US_ASCII));
        else web.loadUrl(origin + "/");
    }

    private void download(Uri link) {
        String name = link.getQueryParameter("name");
        if (name == null || name.isEmpty()) name = "视频.mp4";
        name = name.replaceAll("[^\\p{L}\\p{N} ._()-]", "_");
        Uri video = Uri.parse(origin + link.getPath().replace("/download/", "/video/"));
        try {
            DownloadManager.Request request = new DownloadManager.Request(video);
            request.addRequestHeader("Cookie", CookieManager.getInstance().getCookie(origin));
            request.setTitle(name);
            request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, System.currentTimeMillis() + "-" + name);
            request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            toast("正在保存到手机下载目录");
        } catch (RuntimeException e) { toast("无法开始下载，请检查手机存储和下载管理器。"); }
    }

    private void setWebFullscreen(boolean on) {
        try {
            if (Build.VERSION.SDK_INT >= 28) {
                WindowManager.LayoutParams lp = getWindow().getAttributes();
                lp.layoutInDisplayCutoutMode = on
                        ? WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
                        : WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_DEFAULT;
                getWindow().setAttributes(lp);
            }
            if (Build.VERSION.SDK_INT >= 30) {
                WindowInsetsController c = getWindow().getInsetsController();
                if (c != null) {
                    if (on) {
                        c.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                        c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                    } else {
                        c.show(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                    }
                }
            } else {
                getWindow().getDecorView().setSystemUiVisibility(on
                        ? (View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY)
                        : View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
            }
        } catch (Throwable ignored) {
        }
    }

    private void exitFull() {
        if (full == null) return;
        ((ViewGroup) full.getParent()).removeView(full);
        full = null;
        setWebFullscreen(false);
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        if (callback != null) { callback.onCustomViewHidden(); callback = null; }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == 4 && result == RESULT_OK && data != null && web != null) {
            String id = data.getStringExtra("details");
            if (id != null && id.matches("[0-9]+")) web.loadUrl(origin + "/play/" + id);
        } else if (request == 4 && web != null) {
            web.evaluateJavascript("window.refreshLibrary && refreshLibrary()", null);
        }
    }

    private void toast(String s) { Toast.makeText(this, s, Toast.LENGTH_LONG).show(); }

    @Override public void onBackPressed() {
        if (full != null) exitFull();
        else if (web != null && web.canGoBack()) web.goBack();
        else if (web != null) connectForm(null, null);
        else super.onBackPressed();
    }
}
