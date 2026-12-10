package cn.xueji.mobile;

import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageInfo;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.MimeTypeMap;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

public class Main extends Activity {
    private static final int BG = 0xFFF6F7FB;
    private static final int ACCENT = 0xFF4F63E7;
    private static final int ACCENT_SOFT = 0xFFEEF1FE;
    private static final int INK = 0xFF111827;
    private static final int MUTED = 0xFF6B7280;
    private static final int BORDER = 0xFFE2E8F0;

    private static final int DARK_BG = 0xFF0B0F17;
    private static final int DARK_SURFACE = 0xFF131A28;
    private static final int DARK_ROW = 0xFF192235;
    private static final int DARK_BORDER = 0xFF222D44;
    private static final int DARK_ACCENT = 0xFF7386FF;
    private static final int DARK_ACCENT_SOFT = 0xFF1E2842;
    private static final int DARK_ACCENT_STROKE = 0xFF2D3B5E;
    private static final int DARK_INK = 0xFFF1F5F9;
    private static final int DARK_MUTED = 0xFFA6B2C7;

    private static final int DISCOVERY_PORT = 41888;
    private static final int MAX_HISTORY = 6;

    private LinearLayout screen;
    private WebView web;
    private String origin;
    private View full;
    private WebChromeClient.CustomViewCallback callback;

    private LinearLayout connectedHeader;
    private TextView connectedHostLabel;
    private TextView connectedSwitchBtn;
    private View connectedDivider;
    private LinearLayout connectedErrorBar;
    private boolean mainFrameError;
    private boolean darkMode;

    private final AtomicInteger discoverySeq = new AtomicInteger(0);
    private volatile DatagramSocket activeDiscoverySocket;
    private volatile WifiManager.MulticastLock activeMulticastLock;

    private int dp(int n) {
        return UiUtils.dp(this, n);
    }

    private GradientDrawable roundRect(int fill, int radiusDp, int stroke) {
        return UiUtils.roundRect(this, fill, radiusDp, stroke);
    }

    private class AndroidThemeBridge {
        @JavascriptInterface
        public void setTheme(String theme) {
            final boolean isDark = "dark".equalsIgnoreCase(theme);
            runOnUiThread(() -> {
                darkMode = isDark;
                getPreferences(0).edit().putString("ui_theme", isDark ? "dark" : "light").apply();
                applyConnectedTheme(isDark);
            });
        }
    }

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            darkMode = "dark".equals(getPreferences(0).getString("ui_theme", "light"));
            screen = new LinearLayout(this);
            screen.setOrientation(LinearLayout.VERTICAL);
            screen.setBackgroundColor(darkMode ? DARK_BG : BG);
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
            screen.post(() -> applyStatusBarTheme(darkMode));
            openFromIntent(getIntent());
        } catch (Throwable t) {
            showCrash(t);
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getData() != null) {
            openFromIntent(intent);
        }
    }

    private String appVersionName() {
        try {
            PackageInfo info = getPackageManager().getPackageInfo(getPackageName(), 0);
            if (info != null && info.versionName != null && !info.versionName.isEmpty()) {
                return info.versionName;
            }
        } catch (Throwable ignored) {
        }
        return "2.0.0";
    }

    private void openFromIntent(Intent intent) {
        Uri link = intent == null ? null : intent.getData();
        String address = link == null ? null : link.getQueryParameter("addr");
        String pin = link == null ? null : link.getQueryParameter("pin");
        connectForm(address, pin);
    }

    private void applyStatusBarTheme(boolean dark) {
        try {
            if (Build.VERSION.SDK_INT < 35) {
                getWindow().setStatusBarColor(dark ? DARK_SURFACE : Color.WHITE);
            }
            if (Build.VERSION.SDK_INT >= 30) {
                WindowInsetsController c = getWindow().getInsetsController();
                if (c != null) {
                    c.setSystemBarsAppearance(
                            dark ? 0 : WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS,
                            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS);
                }
            } else {
                View decor = getWindow().peekDecorView();
                if (decor != null) {
                    int flags = decor.getSystemUiVisibility();
                    if (dark) flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                    else flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                    decor.setSystemUiVisibility(flags);
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private void applyConnectedTheme(boolean dark) {
        applyStatusBarTheme(dark);
        if (screen != null && web != null) {
            screen.setBackgroundColor(dark ? DARK_BG : BG);
        }
        if (connectedHeader != null) {
            connectedHeader.setBackgroundColor(dark ? DARK_SURFACE : Color.WHITE);
        }
        if (connectedHostLabel != null) {
            connectedHostLabel.setTextColor(dark ? DARK_MUTED : MUTED);
        }
        if (connectedSwitchBtn != null) {
            connectedSwitchBtn.setTextColor(dark ? DARK_ACCENT : ACCENT);
            connectedSwitchBtn.setBackground(new RippleDrawable(
                    ColorStateList.valueOf(dark ? 0x337386FF : 0x224F63E7),
                    roundRect(dark ? DARK_ACCENT_SOFT : ACCENT_SOFT, 14, dark ? DARK_ACCENT_STROKE : 0xFFD5DCFA),
                    null));
        }
        if (connectedDivider != null) {
            connectedDivider.setBackgroundColor(dark ? DARK_BORDER : BORDER);
        }
    }

    private void showCrash(Throwable t) {
        ScrollView sv = new ScrollView(this);
        TextView tv = new TextView(this);
        tv.setPadding(dp(16), dp(40), dp(16), dp(24));
        tv.setTextColor(Color.BLACK);
        tv.setText("启动异常：" + t.getClass().getSimpleName()
                + (t.getMessage() != null ? "\n\n" + t.getMessage() : "")
                + "\n\n请尝试重新打开学迹。");
        sv.addView(tv);
        setContentView(sv);
    }

    private TextView styledButton(LinearLayout parent, String label, boolean primary, Runnable action) {
        TextView b = new TextView(this);
        b.setText(label);
        b.setGravity(Gravity.CENTER);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        int fill = primary ? (darkMode ? DARK_ACCENT : ACCENT) : (darkMode ? DARK_ROW : Color.WHITE);
        int stroke = primary ? 0 : (darkMode ? DARK_BORDER : BORDER);
        int text = primary ? Color.WHITE : (darkMode ? DARK_INK : INK);
        int ripple = primary ? 0x33FFFFFF : (darkMode ? 0x337386FF : 0x1F4F63E7);
        b.setTextColor(text);
        b.setPadding(dp(16), dp(13), dp(16), dp(13));
        GradientDrawable bg = roundRect(fill, 14, stroke);
        b.setBackground(new RippleDrawable(ColorStateList.valueOf(ripple), bg, null));
        b.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        parent.addView(b, lp);
        return b;
    }

    private List<String> loadHostHistory() {
        List<String> list = new ArrayList<>();
        String raw = getPreferences(0).getString("host_history", "");
        if (!raw.isEmpty()) {
            try {
                JSONArray arr = new JSONArray(raw);
                for (int i = 0; i < arr.length(); i++) {
                    String item = normalizeLanAddress(arr.optString(i, ""));
                    if (item != null && !list.contains(item)) list.add(item);
                }
            } catch (Throwable ignored) {
            }
        }
        String last = normalizeLanAddress(getPreferences(0).getString("address", ""));
        if (last != null && !list.contains(last)) list.add(0, last);
        return list;
    }

    private void recordHostHistory(String normalized) {
        List<String> list = loadHostHistory();
        list.remove(normalized);
        list.add(0, normalized);
        while (list.size() > MAX_HISTORY) list.remove(list.size() - 1);
        JSONArray arr = new JSONArray();
        for (String s : list) arr.put(s);
        getPreferences(0).edit()
                .putString("address", normalized)
                .putString("host_history", arr.toString())
                .apply();
    }

    private void removeHostFromHistory(String addr) {
        List<String> list = loadHostHistory();
        list.remove(addr);
        JSONArray arr = new JSONArray();
        for (String s : list) arr.put(s);
        String nextLast = list.isEmpty() ? "" : list.get(0);
        getPreferences(0).edit()
                .putString("address", nextLast)
                .putString("host_history", arr.toString())
                .apply();
    }

    private void releaseMulticastLock(WifiManager.MulticastLock lock) {
        if (lock != null) {
            try {
                if (lock.isHeld()) lock.release();
            } catch (Throwable ignored) {
            }
        }
    }

    private void stopLanDiscovery() {
        discoverySeq.incrementAndGet();
        DatagramSocket s = activeDiscoverySocket;
        activeDiscoverySocket = null;
        if (s != null) {
            try {
                s.close();
            } catch (Throwable ignored) {
            }
        }
        WifiManager.MulticastLock lock = activeMulticastLock;
        activeMulticastLock = null;
        releaseMulticastLock(lock);
    }

    private void startLanDiscovery(LinearLayout resultsBox, TextView statusText, EditText addrInput) {
        stopLanDiscovery();
        final int seq = discoverySeq.incrementAndGet();
        resultsBox.removeAllViews();
        statusText.setText("正在扫描同一 Wi-Fi 下的学迹电脑…");

        new Thread(() -> {
            Map<String, String> found = new LinkedHashMap<>();
            DatagramSocket sock = null;
            WifiManager.MulticastLock mlock = null;
            try {
                try {
                    WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                    if (wm != null) {
                        mlock = wm.createMulticastLock("xueji-lan-discovery");
                        mlock.setReferenceCounted(false);
                        mlock.acquire();
                        activeMulticastLock = mlock;
                    }
                } catch (Throwable ignored) {
                }

                if (discoverySeq.get() != seq) return;
                sock = new DatagramSocket();
                sock.setBroadcast(true);
                sock.setSoTimeout(300);
                activeDiscoverySocket = sock;

                byte[] probe = "XUEJI_DISCOVER_V1".getBytes(StandardCharsets.UTF_8);
                Set<InetAddress> targets = new LinkedHashSet<>();
                targets.add(InetAddress.getByName("255.255.255.255"));
                try {
                    Enumeration<NetworkInterface> ifaces = NetworkInterface.getNetworkInterfaces();
                    while (ifaces != null && ifaces.hasMoreElements()) {
                        NetworkInterface nif = ifaces.nextElement();
                        if (!nif.isUp() || nif.isLoopback()) continue;
                        for (InterfaceAddress ia : nif.getInterfaceAddresses()) {
                            InetAddress bc = ia.getBroadcast();
                            if (bc != null) targets.add(bc);
                        }
                    }
                } catch (Throwable ignored) {
                }

                long startMs = System.currentTimeMillis();
                long secondSendAt = startMs + 650;
                boolean sentSecond = false;
                for (InetAddress target : targets) {
                    if (discoverySeq.get() != seq) break;
                    try {
                        sock.send(new DatagramPacket(probe, probe.length, target, DISCOVERY_PORT));
                    } catch (Throwable ignored) {
                    }
                }

                byte[] buf = new byte[1024];
                while (discoverySeq.get() == seq && System.currentTimeMillis() - startMs < 2000) {
                    if (!sentSecond && System.currentTimeMillis() >= secondSendAt) {
                        sentSecond = true;
                        for (InetAddress target : targets) {
                            if (discoverySeq.get() != seq) break;
                            try {
                                sock.send(new DatagramPacket(probe, probe.length, target, DISCOVERY_PORT));
                            } catch (Throwable ignored) {
                            }
                        }
                    }
                    try {
                        DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                        sock.receive(pkt);
                        String jsonStr = new String(pkt.getData(), pkt.getOffset(), pkt.getLength(), StandardCharsets.UTF_8).trim();
                        String senderIp = pkt.getAddress() != null ? pkt.getAddress().getHostAddress() : "";
                        String[] discovered = parseDiscoveryResponse(jsonStr, senderIp);
                        if (discovered == null) continue;
                        String normalized = discovered[0];
                        String name = discovered[1];
                        if (!found.containsKey(normalized)) {
                            found.put(normalized, name);
                            final Map<String, String> snapshot = new LinkedHashMap<>(found);
                            runOnUiThread(() -> {
                                if (discoverySeq.get() == seq && !isDestroyed()) {
                                    renderDiscoveredDevices(resultsBox, statusText, addrInput, snapshot, false);
                                }
                            });
                        }
                    } catch (Throwable ignored) {
                    }
                }
            } catch (Throwable ignored) {
            } finally {
                if (sock != null) {
                    try {
                        sock.close();
                    } catch (Throwable ignored) {
                    }
                }
                if (activeDiscoverySocket == sock) activeDiscoverySocket = null;
                if (activeMulticastLock == mlock) activeMulticastLock = null;
                releaseMulticastLock(mlock);
            }
            final Map<String, String> finalFound = new LinkedHashMap<>(found);
            runOnUiThread(() -> {
                if (discoverySeq.get() == seq && !isDestroyed()) {
                    renderDiscoveredDevices(resultsBox, statusText, addrInput, finalFound, true);
                }
            });
        }, "xueji-lan-discovery").start();
    }

    private void renderDiscoveredDevices(LinearLayout box, TextView statusText, EditText addrInput,
                                         Map<String, String> devices, boolean finished) {
        box.removeAllViews();
        if (devices.isEmpty()) {
            statusText.setText(finished ? "暂未发现局域网电脑（请确认电脑已点“开启手机共享”且在同一 Wi-Fi）" : "正在扫描…");
            return;
        }
        statusText.setText(finished ? ("发现 " + devices.size() + " 台电脑，点击即可直接连接") : ("已发现 " + devices.size() + " 台电脑…"));
        int rowBg = darkMode ? DARK_ROW : 0xFFF8FAFC;
        int rowStroke = darkMode ? DARK_BORDER : BORDER;
        int ink = darkMode ? DARK_INK : INK;
        int muted = darkMode ? DARK_MUTED : MUTED;
        int accent = darkMode ? DARK_ACCENT : ACCENT;
        int accentSoft = darkMode ? DARK_ACCENT_SOFT : ACCENT_SOFT;
        int ripple = darkMode ? 0x337386FF : 0x224F63E7;
        for (Map.Entry<String, String> entry : devices.entrySet()) {
            final String address = entry.getKey();
            final String name = entry.getValue();
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(12), dp(10), dp(10), dp(10));
            row.setBackground(new RippleDrawable(
                    ColorStateList.valueOf(ripple), roundRect(rowBg, 12, rowStroke), null));

            LinearLayout info = new LinearLayout(this);
            info.setOrientation(LinearLayout.VERTICAL);
            TextView t1 = new TextView(this);
            t1.setText("💻 " + name);
            t1.setTextColor(ink);
            t1.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
            t1.setTypeface(Typeface.DEFAULT_BOLD);
            TextView t2 = new TextView(this);
            t2.setText(address);
            t2.setTextColor(muted);
            t2.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            info.addView(t1);
            info.addView(t2);
            row.addView(info, new LinearLayout.LayoutParams(0, -2, 1f));

            TextView goPill = new TextView(this);
            goPill.setText("连接");
            goPill.setTextColor(accent);
            goPill.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            goPill.setTypeface(Typeface.DEFAULT_BOLD);
            goPill.setPadding(dp(12), dp(5), dp(12), dp(5));
            goPill.setBackground(roundRect(accentSoft, 10, 0));
            row.addView(goPill);

            row.setOnClickListener(v -> {
                addrInput.setText(address);
                connect(address, null);
            });
            LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(-1, -2);
            rlp.topMargin = dp(8);
            box.addView(row, rlp);
        }
    }

    private void renderHistoryList(LinearLayout historyBox, EditText addrInput) {
        historyBox.removeAllViews();
        List<String> history = loadHostHistory();
        int rowBg = darkMode ? DARK_ROW : 0xFFF8FAFC;
        int rowStroke = darkMode ? DARK_BORDER : BORDER;
        int ink = darkMode ? DARK_INK : INK;
        int muted = darkMode ? DARK_MUTED : MUTED;
        int ripple = darkMode ? 0x337386FF : 0x224F63E7;
        if (history.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("暂无历史连接记录");
            empty.setTextColor(muted);
            empty.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
            historyBox.addView(empty);
            return;
        }
        for (final String item : history) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(12), dp(9), dp(8), dp(9));
            row.setBackground(new RippleDrawable(
                    ColorStateList.valueOf(ripple), roundRect(rowBg, 12, rowStroke), null));

            TextView tv = new TextView(this);
            tv.setText("🕒  " + item);
            tv.setTextColor(ink);
            tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
            tv.setSingleLine();
            tv.setEllipsize(TextUtils.TruncateAt.END);
            row.addView(tv, new LinearLayout.LayoutParams(0, -2, 1f));

            TextView del = new TextView(this);
            del.setText("✕");
            del.setTextColor(muted);
            del.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
            del.setPadding(dp(10), dp(4), dp(8), dp(4));
            del.setOnClickListener(v -> {
                removeHostFromHistory(item);
                renderHistoryList(historyBox, addrInput);
            });
            row.addView(del);

            row.setOnClickListener(v -> {
                addrInput.setText(item);
                connect(item, null);
            });
            LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(-1, -2);
            rlp.topMargin = dp(7);
            historyBox.addView(row, rlp);
        }
    }

    private void destroyWebView() {
        exitFull();
        connectedHeader = null;
        connectedHostLabel = null;
        connectedSwitchBtn = null;
        connectedDivider = null;
        connectedErrorBar = null;
        if (web != null) {
            ViewGroup parent = (ViewGroup) web.getParent();
            if (parent != null) parent.removeView(web);
            web.stopLoading();
            web.destroy();
            web = null;
        }
    }

    private void connectForm(String suggested, String pin) {
        stopLanDiscovery();
        destroyWebView();
        screen.removeAllViews();
        int bg = darkMode ? DARK_BG : BG;
        int cardBg = darkMode ? DARK_SURFACE : Color.WHITE;
        int cardStroke = darkMode ? DARK_BORDER : 0xFFE5EAF2;
        int inputBg = darkMode ? DARK_ROW : 0xFFF8FAFC;
        int inputStroke = darkMode ? DARK_BORDER : BORDER;
        int ink = darkMode ? DARK_INK : INK;
        int muted = darkMode ? DARK_MUTED : MUTED;
        int accent = darkMode ? DARK_ACCENT : ACCENT;
        int accentSoft = darkMode ? DARK_ACCENT_SOFT : ACCENT_SOFT;
        int ripple = darkMode ? 0x337386FF : 0x224F63E7;

        screen.setBackgroundColor(bg);
        applyStatusBarTheme(darkMode);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        screen.addView(scroll, new LinearLayout.LayoutParams(-1, -1));

        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(20), dp(22), dp(20), dp(28));
        scroll.addView(form, new LinearLayout.LayoutParams(-1, -2));

        // Primary Connect Card
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(20), dp(22), dp(20), dp(20));
        card.setBackground(roundRect(cardBg, 20, cardStroke));
        form.addView(card, new LinearLayout.LayoutParams(-1, -2));

        TextView badge = new TextView(this);
        badge.setText("学迹 " + appVersionName() + " · 局域网伴侣");
        badge.setTextColor(accent);
        badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        badge.setTypeface(Typeface.DEFAULT_BOLD);
        badge.setPadding(dp(11), dp(4), dp(11), dp(4));
        badge.setBackground(roundRect(accentSoft, 12, 0));
        card.addView(badge, new LinearLayout.LayoutParams(-2, -2));

        TextView title = new TextView(this);
        title.setText("连接学迹视频库");
        title.setTextColor(ink);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 23f);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(-1, -2);
        tlp.topMargin = dp(10);
        card.addView(title, tlp);

        TextView help = new TextView(this);
        help.setText(pin != null && pin.matches("[0-9]{8}")
                ? "已识别扫码地址与配对码，点击下方按钮立即连接。"
                : "在电脑端「📱 手机连接」开启共享后，可直接点下方自动发现的电脑，或输入局域网地址。");
        help.setTextColor(muted);
        help.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f);
        help.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams hlp = new LinearLayout.LayoutParams(-1, -2);
        hlp.topMargin = dp(6);
        card.addView(help, hlp);

        EditText addr = new EditText(this);
        addr.setSingleLine();
        addr.setHint("192.168.1.10:8080");
        addr.setHintTextColor(darkMode ? 0xFF6B7B99 : 0xFF93A39E);
        addr.setTextColor(ink);
        addr.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
        addr.setPadding(dp(14), dp(12), dp(14), dp(12));
        addr.setBackground(roundRect(inputBg, 12, inputStroke));
        String initialAddr = suggested == null ? getPreferences(0).getString("address", "") : suggested;
        addr.setText(initialAddr);
        LinearLayout.LayoutParams alp = new LinearLayout.LayoutParams(-1, -2);
        alp.topMargin = dp(14);
        card.addView(addr, alp);

        styledButton(card, "连接电脑", true, () -> {
            String entered = addr.getText().toString().trim();
            // Only forward QR PIN if user did not change the target host address.
            String activePin = (suggested != null && suggested.trim().equals(entered)) ? pin : null;
            connect(entered, activePin);
        });
        styledButton(card, "查看手机已下载的视频", false, () -> {
            try {
                startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS));
            } catch (ActivityNotFoundException e) {
                toast("系统未安装下载管理应用");
            }
        });

        // Auto-Discovery Card
        LinearLayout discCard = new LinearLayout(this);
        discCard.setOrientation(LinearLayout.VERTICAL);
        discCard.setPadding(dp(18), dp(16), dp(18), dp(16));
        discCard.setBackground(roundRect(cardBg, 18, cardStroke));
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(-1, -2);
        dlp.topMargin = dp(14);
        form.addView(discCard, dlp);

        LinearLayout discHead = new LinearLayout(this);
        discHead.setOrientation(LinearLayout.HORIZONTAL);
        discHead.setGravity(Gravity.CENTER_VERTICAL);
        TextView discTitle = new TextView(this);
        discTitle.setText("📡 局域网自动发现");
        discTitle.setTextColor(ink);
        discTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f);
        discTitle.setTypeface(Typeface.DEFAULT_BOLD);
        discHead.addView(discTitle, new LinearLayout.LayoutParams(0, -2, 1f));

        TextView rescanBtn = new TextView(this);
        rescanBtn.setText("↻ 重新扫描");
        rescanBtn.setTextColor(accent);
        rescanBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        rescanBtn.setTypeface(Typeface.DEFAULT_BOLD);
        rescanBtn.setPadding(dp(10), dp(4), dp(10), dp(4));
        rescanBtn.setBackground(new RippleDrawable(
                ColorStateList.valueOf(ripple), roundRect(accentSoft, 10, 0), null));
        discHead.addView(rescanBtn);
        discCard.addView(discHead, new LinearLayout.LayoutParams(-1, -2));

        TextView discStatus = new TextView(this);
        discStatus.setTextColor(muted);
        discStatus.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        LinearLayout.LayoutParams dslp = new LinearLayout.LayoutParams(-1, -2);
        dslp.topMargin = dp(6);
        discCard.addView(discStatus, dslp);

        LinearLayout discResults = new LinearLayout(this);
        discResults.setOrientation(LinearLayout.VERTICAL);
        discCard.addView(discResults, new LinearLayout.LayoutParams(-1, -2));

        rescanBtn.setOnClickListener(v -> startLanDiscovery(discResults, discStatus, addr));
        startLanDiscovery(discResults, discStatus, addr);

        // Saved Host History Card
        LinearLayout histCard = new LinearLayout(this);
        histCard.setOrientation(LinearLayout.VERTICAL);
        histCard.setPadding(dp(18), dp(16), dp(18), dp(16));
        histCard.setBackground(roundRect(cardBg, 18, cardStroke));
        LinearLayout.LayoutParams hclp = new LinearLayout.LayoutParams(-1, -2);
        hclp.topMargin = dp(14);
        form.addView(histCard, hclp);

        TextView histTitle = new TextView(this);
        histTitle.setText("🕒 最近连接过的电脑");
        histTitle.setTextColor(ink);
        histTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f);
        histTitle.setTypeface(Typeface.DEFAULT_BOLD);
        histCard.addView(histTitle);

        LinearLayout histList = new LinearLayout(this);
        histList.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams hllp = new LinearLayout.LayoutParams(-1, -2);
        hllp.topMargin = dp(4);
        histCard.addView(histList, hllp);
        renderHistoryList(histList, addr);
    }

    /** Parse and normalize a strict decimal LAN IPv4:port (rejecting octal leading zeros like 010.x). */
    static String normalizeLanAddress(String raw) {
        if (raw == null || !raw.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}:[0-9]{1,5}")) return null;
        String[] halves = raw.split(":");
        String[] parts = halves[0].split("\\.");
        int[] octets = new int[4];
        for (int i = 0; i < 4; i++) {
            if (parts[i].length() > 1 && parts[i].startsWith("0")) return null;
            int v = Integer.parseInt(parts[i]);
            if (v < 0 || v > 255) return null;
            octets[i] = v;
        }
        int port = Integer.parseInt(halves[1]);
        if (port < 1 || port > 65535) return null;
        int a = octets[0], b = octets[1];
        boolean isLan = (a == 10)
                || (a == 192 && b == 168)
                || (a == 172 && b >= 16 && b <= 31)
                || (a == 169 && b == 254);
        if (!isLan) return null;
        return a + "." + b + "." + octets[2] + "." + octets[3] + ":" + port;
    }

    private void connect(String address, String pin) {
        String normalized = normalizeLanAddress(address);
        if (normalized == null) {
            toast("请输入有效的局域网 IP 地址和端口（如 192.168.1.10:8080）");
            return;
        }
        stopLanDiscovery();
        origin = "http://" + normalized;
        recordHostHistory(normalized);
        destroyWebView();
        screen.removeAllViews();

        connectedHeader = new LinearLayout(this);
        connectedHeader.setOrientation(LinearLayout.HORIZONTAL);
        connectedHeader.setGravity(Gravity.CENTER_VERTICAL);
        connectedHeader.setPadding(dp(14), dp(8), dp(12), dp(8));

        connectedHostLabel = new TextView(this);
        connectedHostLabel.setText("◌  连接中  " + normalized);
        connectedHostLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        connectedHostLabel.setSingleLine();
        connectedHostLabel.setEllipsize(TextUtils.TruncateAt.END);
        connectedHeader.addView(connectedHostLabel, new LinearLayout.LayoutParams(0, -2, 1f));

        connectedSwitchBtn = new TextView(this);
        connectedSwitchBtn.setText("更换电脑");
        connectedSwitchBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        connectedSwitchBtn.setTypeface(Typeface.DEFAULT_BOLD);
        connectedSwitchBtn.setPadding(dp(12), dp(5), dp(12), dp(5));
        connectedSwitchBtn.setOnClickListener(v -> connectForm(null, null));
        connectedHeader.addView(connectedSwitchBtn);
        screen.addView(connectedHeader, new LinearLayout.LayoutParams(-1, -2));

        connectedDivider = new View(this);
        screen.addView(connectedDivider, new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));

        connectedErrorBar = new LinearLayout(this);
        connectedErrorBar.setOrientation(LinearLayout.HORIZONTAL);
        connectedErrorBar.setGravity(Gravity.CENTER_VERTICAL);
        connectedErrorBar.setPadding(dp(14), dp(10), dp(12), dp(10));
        connectedErrorBar.setBackgroundColor(0xFF991B1B);
        connectedErrorBar.setVisibility(View.GONE);
        TextView errText = new TextView(this);
        errText.setText("无法连接电脑，请检查共享与 Wi-Fi");
        errText.setTextColor(Color.WHITE);
        errText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        connectedErrorBar.addView(errText, new LinearLayout.LayoutParams(0, -2, 1f));
        TextView retryBtn = new TextView(this);
        retryBtn.setText("↻ 重试");
        retryBtn.setTextColor(Color.WHITE);
        retryBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        retryBtn.setTypeface(Typeface.DEFAULT_BOLD);
        retryBtn.setPadding(dp(12), dp(5), dp(12), dp(5));
        retryBtn.setBackground(roundRect(0x33FFFFFF, 10, 0x55FFFFFF));
        retryBtn.setOnClickListener(v -> {
            if (web != null) {
                mainFrameError = false;
                connectedErrorBar.setVisibility(View.GONE);
                if (connectedHostLabel != null) connectedHostLabel.setText("◌  重连中  " + normalized);
                web.reload();
            }
        });
        connectedErrorBar.addView(retryBtn);
        screen.addView(connectedErrorBar, new LinearLayout.LayoutParams(-1, -2));
        mainFrameError = false;

        web = new WebView(this);
        screen.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setMediaPlaybackRequiresUserGesture(false);
        web.addJavascriptInterface(new AndroidThemeBridge(), "XueJiAndroid");

        applyConnectedTheme(darkMode);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                mainFrameError = false;
                if (connectedErrorBar != null) connectedErrorBar.setVisibility(View.GONE);
                if (connectedHostLabel != null) connectedHostLabel.setText("◌  连接中  " + normalized);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (!mainFrameError && connectedHostLabel != null) {
                    connectedHostLabel.setText("●  已连接  " + normalized);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView w, WebResourceRequest req) {
                Uri uri = req.getUrl();
                if (!origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return true;
                if (req.isForMainFrame() && uri.getPath() != null && uri.getPath().matches("/play/[0-9]+")) {
                    String cookie = CookieManager.getInstance().getCookie(origin);
                    if (cookie == null || cookie.isEmpty()) {
                        toast("配对状态已失效，请重新配对后再播放");
                        w.loadUrl(origin + "/");
                        return true;
                    }
                    Intent player = new Intent(Main.this, Player.class);
                    player.putExtra("url", origin + uri.getPath().replace("/play/", "/video/"));
                    player.putExtra("cookie", cookie);
                    player.putExtra("queue", uri.getQueryParameter("queue"));
                    String posParam = uri.getQueryParameter("pos");
                    if (posParam != null && !posParam.isEmpty()) {
                        try {
                            player.putExtra("startPosMs", (long) (Double.parseDouble(posParam) * 1000.0));
                        } catch (NumberFormatException ignored) {
                        }
                    }
                    startActivityForResult(player, 4);
                    return true;
                }
                if (uri.getPath() != null && uri.getPath().matches("/download/[0-9]+")) {
                    download(uri);
                    return true;
                }
                return false;
            }

            @Override
            public void onReceivedError(WebView w, WebResourceRequest req, WebResourceError error) {
                if (req.isForMainFrame()) {
                    mainFrameError = true;
                    if (connectedHostLabel != null) connectedHostLabel.setText("✕  连接失败  " + normalized);
                    if (connectedErrorBar != null) connectedErrorBar.setVisibility(View.VISIBLE);
                    toast("无法连接，请检查电脑共享、Wi-Fi 和防火墙。");
                }
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onShowCustomView(View view, CustomViewCallback cb) {
                if (full != null) {
                    cb.onCustomViewHidden();
                    return;
                }
                full = view;
                callback = cb;
                ((ViewGroup) getWindow().getDecorView()).addView(view, new ViewGroup.LayoutParams(-1, -1));
                view.setBackgroundColor(Color.BLACK);
                UiUtils.applyImmersiveSystemBars(Main.this, true, darkMode);
                setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
            }

            @Override
            public void onHideCustomView() {
                exitFull();
            }
        });
        if (pin != null && pin.matches("[0-9]{8}")) {
            web.postUrl(origin + "/pair", ("pin=" + pin).getBytes(StandardCharsets.US_ASCII));
        } else {
            web.loadUrl(origin + "/");
        }
    }

    static String safeDownloadName(String raw) {
        String name = (raw == null || raw.isEmpty()) ? "视频.mp4" : raw.replaceAll("[^\\p{L}\\p{N} ._()-]", "_");
        int dot = name.lastIndexOf('.');
        String ext = (dot > 0 && name.length() - dot <= 8) ? name.substring(dot) : ".mp4";
        String stem = (dot > 0 && name.length() - dot <= 8) ? name.substring(0, dot) : name;
        if (stem.length() > 55) stem = stem.substring(0, 55);
        return System.currentTimeMillis() + "-" + stem + ext;
    }

    /** Minimal pure-JDK flat JSON object parser so discovery validation needs no Android stubs in unit tests. */
    private static String unescapeJsonString(String src, int start, int[] outNext) {
        StringBuilder sb = new StringBuilder();
        int i = start + 1;
        int n = src.length();
        while (i < n) {
            char c = src.charAt(i++);
            if (c == '"') {
                outNext[0] = i;
                return sb.toString();
            }
            if (c == '\\') {
                if (i >= n) return null;
                char esc = src.charAt(i++);
                if (esc == '"' || esc == '\\' || esc == '/') sb.append(esc);
                else if (esc == 'b') sb.append('\b');
                else if (esc == 'f') sb.append('\f');
                else if (esc == 'n') sb.append('\n');
                else if (esc == 'r') sb.append('\r');
                else if (esc == 't') sb.append('\t');
                else if (esc == 'u' && i + 4 <= n) {
                    try {
                        sb.append((char) Integer.parseInt(src.substring(i, i + 4), 16));
                        i += 4;
                    } catch (NumberFormatException e) {
                        return null;
                    }
                } else {
                    return null;
                }
            } else {
                sb.append(c);
            }
        }
        return null;
    }

    private static Map<String, String> parseFlatJsonObject(String jsonStr) {
        String s = jsonStr == null ? "" : jsonStr.trim();
        int n = s.length();
        if (n < 2 || s.charAt(0) != '{' || s.charAt(n - 1) != '}') return null;
        Map<String, String> out = new LinkedHashMap<>();
        int i = 1;
        int[] next = new int[1];
        while (i < n - 1) {
            while (i < n - 1 && (Character.isWhitespace(s.charAt(i)) || s.charAt(i) == ',')) i++;
            if (i >= n - 1) break;
            if (s.charAt(i) != '"') return null;
            String key = unescapeJsonString(s, i, next);
            if (key == null) return null;
            i = next[0];
            while (i < n - 1 && Character.isWhitespace(s.charAt(i))) i++;
            if (i >= n - 1 || s.charAt(i) != ':') return null;
            i++;
            while (i < n - 1 && Character.isWhitespace(s.charAt(i))) i++;
            if (i >= n - 1) return null;
            char ch = s.charAt(i);
            if (ch == '"') {
                String val = unescapeJsonString(s, i, next);
                if (val == null) return null;
                out.put(key, val);
                i = next[0];
            } else {
                int valStart = i;
                while (i < n - 1 && s.charAt(i) != ',') i++;
                String rawVal = s.substring(valStart, i).trim();
                if (!"null".equals(rawVal)) {
                    out.put(key, rawVal);
                }
            }
        }
        return out;
    }

    /** Parse and validate a LAN UDP discovery response against the packet's actual sender IP. */
    static String[] parseDiscoveryResponse(String jsonStr, String senderIp) {
        if (jsonStr == null || senderIp == null) return null;
        String expectedSender = senderIp.trim();
        if (expectedSender.isEmpty()) return null;
        try {
            Map<String, String> obj = parseFlatJsonObject(jsonStr);
            if (obj == null || !"xueji".equals(obj.get("app"))) return null;
            String rawHost = obj.get("host");
            String host = rawHost == null ? "" : rawHost.trim();
            if (host.isEmpty()) {
                host = expectedSender;
            } else if (!host.equals(expectedSender)) {
                return null;
            }
            String portStr = obj.get("port");
            int port = portStr == null ? 0 : Integer.parseInt(portStr.trim());
            String normalized = normalizeLanAddress(host + ":" + port);
            if (normalized == null) return null;
            String rawName = obj.get("name");
            String name = rawName == null ? "学迹电脑" : rawName.trim();
            if (name.isEmpty()) name = "学迹电脑";
            return new String[]{normalized, name};
        } catch (Throwable ignored) {
            return null;
        }
    }

    private void download(Uri link) {
        String cookie = CookieManager.getInstance().getCookie(origin);
        if (cookie == null || cookie.isEmpty()) {
            toast("配对状态已失效，请重新连接电脑");
            return;
        }
        String rawName = link.getQueryParameter("name");
        String fileName = safeDownloadName(rawName);
        Uri video = Uri.parse(origin + link.getPath().replace("/download/", "/video/"));
        try {
            DownloadManager.Request request = new DownloadManager.Request(video);
            request.addRequestHeader("Cookie", cookie);
            int dot = fileName.lastIndexOf('.');
            String ext = (dot > 0 && dot + 1 < fileName.length())
                    ? fileName.substring(dot + 1).toLowerCase(Locale.ROOT)
                    : "mp4";
            String mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
            request.setMimeType(mime != null && !mime.isEmpty() ? mime : "video/*");
            request.setTitle(rawName == null || rawName.isEmpty() ? fileName : rawName);
            request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, fileName);
            request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            toast("正在保存到手机下载目录");
        } catch (RuntimeException e) {
            toast("无法开始下载，请检查手机存储和下载管理器。");
        }
    }

    private void exitFull() {
        if (full == null) return;
        if (full.getParent() instanceof ViewGroup) {
            ((ViewGroup) full.getParent()).removeView(full);
        }
        full = null;
        UiUtils.applyImmersiveSystemBars(this, false, darkMode);
        applyStatusBarTheme(darkMode);
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        if (callback != null) {
            callback.onCustomViewHidden();
            callback = null;
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == 4 && result == RESULT_OK && data != null && web != null) {
            String id = data.getStringExtra("details");
            if (id != null && id.matches("[0-9]+")) web.loadUrl(origin + "/play/" + id);
        } else if (request == 4 && web != null) {
            web.evaluateJavascript("window.refreshLibrary && refreshLibrary()", null);
        }
    }

    @Override
    protected void onPause() {
        if (web != null) web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
    }

    @Override
    protected void onDestroy() {
        stopLanDiscovery();
        destroyWebView();
        super.onDestroy();
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    @Override
    public void onBackPressed() {
        if (full != null) {
            exitFull();
            return;
        }
        if (web != null) {
            final WebView activeWeb = web;
            activeWeb.evaluateJavascript(
                    "(function(){return window.handleAndroidBack?window.handleAndroidBack():false;})()",
                    res -> {
                        if ("true".equals(res) || web != activeWeb || isDestroyed()) return;
                        if (activeWeb.canGoBack()) activeWeb.goBack();
                        else connectForm(null, null);
                    });
            return;
        }
        super.onBackPressed();
    }
}
