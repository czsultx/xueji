package cn.xueji.mobile;

import android.animation.Animator;
import android.animation.AnimatorListenerAdapter;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.PictureInPictureParams;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ActivityInfo;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.ClipDrawable;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.os.storage.StorageManager;
import android.provider.Settings;
import android.text.InputFilter;
import android.text.TextUtils;
import android.util.Base64;
import android.util.Rational;
import android.util.TypedValue;
import android.view.DisplayCutout;
import android.view.GestureDetector;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.TextureView;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.videolan.libvlc.LibVLC;
import org.videolan.libvlc.Media;
import org.videolan.libvlc.MediaPlayer;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Calendar;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

public class Player extends Activity {
    private static final int ACCENT = 0xFF7386FF;
    private static final int CORAL = 0xFFFB7185;
    private static final int AMBER = 0xFFFBBF24;
    private static final int SURFACE_GLASS = 0xA8111827;
    private static final int SURFACE_BORDER = 0x2AFFFFFF;
    private static final int DRAWER_BG = 0xF4111827;
    private static final int TEXT_MUTED = 0xB8D2DCF0;

    private static final int SCALE_FIT = 0;
    private static final int SCALE_FILL = 1;
    private static final int SCALE_STRETCH = 2;
    private static final String[] SCALE_NAMES = {"适应", "铺满", "拉伸"};

    private static final int GESTURE_NONE = 0;
    private static final int GESTURE_SEEK = 1;
    private static final int GESTURE_BRIGHTNESS = 2;
    private static final int GESTURE_VOLUME = 3;

    private static final int DRAWER_NONE = 0;
    private static final int DRAWER_SPEED = 1;
    private static final int DRAWER_PLAYLIST = 2;
    private static final int DRAWER_MARKERS = 3;
    private static final int DRAWER_MORE = 4;

    private static final String[] LEARNING_STATES = {"未学", "在学", "已学"};

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final SimpleDateFormat clockFmt = new SimpleDateFormat("HH:mm", Locale.ROOT);
    private final SimpleDateFormat milkDateFmt = new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.ROOT);
    private final ExecutorService mediaExecutor = Executors.newSingleThreadExecutor();
    private final ExecutorService bgExecutor = Executors.newSingleThreadExecutor();

    private final BroadcastReceiver noisyReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(intent.getAction())
                    && player != null && player.isPlaying()) {
                player.pause();
            }
        }
    };

    private LibVLC engine;
    private MediaPlayer player;
    private ParcelFileDescriptor descriptor;
    private LibraryFile file;
    private LibraryApi api;
    private PlayerAudioFocus audioFocus;
    private AlertDialog activeDialog;

    private FrameLayout stage;
    private TextureView picture;
    private View gestureLayer;

    private LinearLayout topBar;
    private TextView titleView;
    private TextView subtitleView;
    private TextView heartBtn;
    private TextView milkBtn;
    private TextView scaleBtn;
    private IconView backIcon;

    private LinearLayout centerControls;
    private IconView centerPlayIcon;
    private TextView nextEpisodePrompt;
    private FrameLayout lockBtn;
    private IconView lockIcon;

    private LinearLayout hudBox;
    private ProgressBar hudSpinner;
    private TextView hudTitle;
    private TextView hudSub;
    private ProgressBar hudBar;
    private TextView speedBanner;

    private LinearLayout subBox;
    private TextView subTransView;
    private TextView subOrigView;

    private LinearLayout bottomBar;
    private TextView curTimeView;
    private TextView totalTimeView;
    private MarkerSeekBar seek;
    private IconView miniPlayIcon;
    private FrameLayout nextBtn;
    private TextView speedBtn;
    private TextView markerBtn;
    private TextView playlistBtn;
    private IconView fullscreenIcon;
    private FrameLayout fullscreenBtn;

    private FrameLayout drawerOverlay;
    private LinearLayout drawerPanel;
    private TextView drawerTitleView;
    private LinearLayout drawerBody;
    private ScrollView drawerScroll;
    private ListView drawerList;

    private JSONObject info;
    private JSONArray playlist = new JSONArray();
    private String currentUrl;

    private boolean dragging, holding, hardware, ended, foreground, loading, noisyRegistered, inPip;
    private boolean chromeVisible = true, locked, enteredLandscape, pinching;
    private int scaleMode = SCALE_FIT;
    private int activeDrawer = DRAWER_NONE;
    private int gestureMode = GESTURE_NONE;
    private int insetL, insetT, insetR, insetB;

    private float speed = 1f, zoom = 1f;
    private double aspect = 16.0 / 9.0;
    private long restore, id, lastSave, videoGeneration;
    private long lastSavedPosMs = -1;
    private long loopA = -1, loopB = -1;
    private boolean loopActive;
    private String lastSubtitleText = "";

    private String aiSubMode = "off";
    private List<SubtitleOverlayHelper.Cue> aiSubCues = Collections.emptyList();
    private int aiSubSeq;
    private boolean aiSubComplete;
    private boolean aiSubActive;
    private String aiSubStatus = "idle";
    private String lastSubTop = "";
    private String lastSubBot = "";

    private float startBrightness;
    private int startVolume;
    private long seekStartPos, seekTargetPos, seekDuration;

    private int dp(int n) { return UiUtils.dp(this, n); }
    private float dpf(float n) { return UiUtils.dpf(this, n); }
    private Drawable withRipple(Drawable bg) { return UiUtils.withRipple(bg, 0x38FFFFFF); }
    private GradientDrawable roundRect(int fill, int r, int stroke) { return UiUtils.roundRect(this, fill, r, stroke); }
    private GradientDrawable circleBg(int fill, int stroke) { return UiUtils.circleBg(this, fill, stroke); }

    private boolean isLandscape() {
        return getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
    }

    private void notice(String text) {
        if (!isDestroyed() && !isFinishing() && text != null && !text.isEmpty()) {
            Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
        }
    }

    private void applySystemBars() {
        UiUtils.applyImmersiveSystemBars(this, true, true);
    }

    private void setKeepScreenOn(boolean on) {
        try {
            if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } catch (Throwable ignored) {
        }
    }

    private void setNoisyReceiver(boolean register) {
        if (register == noisyRegistered) return;
        try {
            if (register) {
                registerReceiver(noisyReceiver, new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY));
                noisyRegistered = true;
            } else {
                unregisterReceiver(noisyReceiver);
                noisyRegistered = false;
            }
        } catch (Throwable ignored) {
            noisyRegistered = false;
        }
    }

    private void updateSeekLoop() {
        if (seek == null) return;
        long duration = player == null ? 0 : Math.max(0, player.getLength());
        if (duration <= 0) {
            seek.setLoopFractions(-1f, -1f);
            return;
        }
        float a = loopA >= 0 ? Math.max(0f, Math.min(1f, (float) loopA / duration)) : -1f;
        float b = loopB >= 0 ? Math.max(0f, Math.min(1f, (float) loopB / duration)) : -1f;
        seek.setLoopFractions(a, b);
    }

    private void clearLoop() {
        loopA = -1;
        loopB = -1;
        loopActive = false;
        updateSeekLoop();
        updateSubtitle();
    }

    private void sync(String op, LibraryApi.Result result, Object... extras) {
        if (api == null) return;
        JSONObject data = LibraryApi.args(extras);
        long generation = videoGeneration;
        try {
            data.put("op", op);
            data.put("id", id);
        } catch (JSONException e) {
            throw new IllegalArgumentException(e);
        }
        api.send(data, v -> {
            if (generation == videoGeneration && !isDestroyed() && result != null) {
                result.accept(v);
            }
        }, this::notice);
    }

    private void updateInfo(Object value) {
        if (!(value instanceof JSONObject)) return;
        info = (JSONObject) value;
        titleView.setText(info.optString("name"));
        updateHeartStyle(info.optLong("favorite"));
        JSONObject milk = info.optJSONObject("milk");
        updateMilkStyle(milk == null ? 0 : milk.optLong("year"), milk == null ? 0 : milk.optLong("total"));
        JSONArray markers = info.optJSONArray("markers");
        int mCount = markers == null ? 0 : markers.length();
        markerBtn.setText(mCount > 0 ? "标记 " + mCount : "标记");
        updateSeekMarkers();
        updateSubtitle();
        if (activeDrawer == DRAWER_MARKERS) {
            populateMarkersDrawer();
        } else if (activeDrawer == DRAWER_MORE) {
            populateMoreDrawer();
        }
    }

    private void updateHeartStyle(long fav) {
        boolean land = isLandscape();
        heartBtn.setText(fav > 0 ? "♥ " + fav : (land ? "♡ 喜欢" : "♡"));
        heartBtn.setTextColor(fav > 0 ? CORAL : Color.WHITE);
        heartBtn.setBackground(withRipple(roundRect(fav > 0 ? 0x44FB7185 : SURFACE_GLASS, 18, fav > 0 ? 0x88FB7185 : SURFACE_BORDER)));
    }

    private void updateMilkStyle(long yearCount, long totalCount) {
        if (milkBtn == null) return;
        boolean land = isLandscape();
        milkBtn.setText(yearCount > 0 ? "🥛 " + yearCount : (land ? "🥛 牛奶" : "🥛"));
        milkBtn.setTextColor(totalCount > 0 ? AMBER : Color.WHITE);
        milkBtn.setBackground(withRipple(roundRect(
                totalCount > 0 ? 0x44F5C26B : SURFACE_GLASS, 18,
                totalCount > 0 ? 0x88F5C26B : SURFACE_BORDER)));
    }

    private void updateSeekMarkers() {
        if (seek == null) return;
        JSONArray markers = info == null ? null : info.optJSONArray("markers");
        long duration = player == null ? 0 : Math.max(0, player.getLength());
        if (markers == null || markers.length() == 0 || duration <= 0) {
            seek.setMarkerFractions(null);
            return;
        }
        float[] fracs = new float[markers.length()];
        int count = 0;
        for (int i = 0; i < markers.length(); i++) {
            JSONObject m = markers.optJSONObject(i);
            if (m == null) continue;
            float f = (float) (m.optDouble("time", 0) * 1000.0 / duration);
            if (f >= 0f && f <= 1f) fracs[count++] = f;
        }
        seek.setMarkerFractions(count == fracs.length ? fracs : Arrays.copyOf(fracs, count));
    }

    private void updateSubtitle() {
        StringBuilder sb = new StringBuilder();
        int idx = currentPlaylistIndex();
        if (idx >= 0 && playlist.length() > 1) {
            sb.append("第 ").append(idx + 1).append("/").append(playlist.length()).append(" 集  ·  ");
        }
        sb.append(hardware ? "硬解" : "软解");
        if (Math.abs(speed - 1f) > 0.01f) {
            sb.append("  ·  ").append(UiUtils.formatSpeed(speed));
        }
        if (zoom > 1.02f || zoom < 0.98f) {
            sb.append("  ·  ").append(Math.round(zoom * 100)).append("%");
        }
        if (loopActive && loopA >= 0 && loopB > loopA) {
            sb.append("  ·  A-B 循环");
        }
        sb.append("  ·  ").append(clockFmt.format(new Date()));
        String next = sb.toString();
        if (!next.equals(lastSubtitleText)) {
            lastSubtitleText = next;
            subtitleView.setText(next);
        }
    }

    private int currentPlaylistIndex() {
        for (int i = 0; i < playlist.length(); i++) {
            JSONObject item = playlist.optJSONObject(i);
            if (item != null && item.optLong("id") == id) return i;
        }
        return -1;
    }

    private void updatePlaylistUi() {
        int total = playlist.length();
        int idx = currentPlaylistIndex();
        boolean hasNext = idx >= 0 && idx + 1 < total;
        nextBtn.setVisibility(hasNext ? View.VISIBLE : View.GONE);
        playlistBtn.setText(total > 0 ? "选集 " + total : "选集");
        updateSubtitle();
    }

    private void savePosition() {
        savePosition(false, false);
    }

    private void savePosition(boolean force, boolean fireAndForget) {
        if (api == null || info == null || player == null || restore > 0) return;
        long duration = player.getLength();
        long pos = player.getTime();
        if (duration <= 0 || pos < 0) return;
        long now = SystemClock.elapsedRealtime();
        if (!force && lastSavedPosMs >= 0 && Math.abs(pos - lastSavedPosMs) < 1000 && now - lastSave < 2000) {
            return;
        }
        JSONObject data = LibraryApi.args(
                "op", "progress",
                "id", id,
                "stamp", info.optJSONArray("stamp"),
                "position", pos / 1000.0,
                "duration", duration / 1000.0);
        if (fireAndForget) {
            api.sendFireAndForget(data);
        } else {
            api.send(data, null, this::notice);
        }
        lastSave = now;
        lastSavedPosMs = pos;
    }

    private void saveCompletedPosition() {
        if (api == null || info == null || player == null) return;
        long duration = player.getLength();
        if (duration <= 0) return;
        JSONObject data = LibraryApi.args(
                "op", "progress",
                "id", id,
                "stamp", info.optJSONArray("stamp"),
                "position", duration / 1000.0,
                "duration", duration / 1000.0);
        api.sendFireAndForget(data);
        lastSave = SystemClock.elapsedRealtime();
        lastSavedPosMs = duration;
    }

    private void loadInfo(long position) {
        sync("open", v -> {
            updateInfo(v);
            JSONObject progress = info == null ? null : info.optJSONObject("progress");
            if (position <= 0 && progress != null) {
                double seconds = progress.optDouble("position", 0);
                if (seconds > 0 && seconds < progress.optDouble("duration", 0) - 2) {
                    restore = (long) (seconds * 1000);
                    if (player != null && player.isSeekable() && player.getLength() > 0) {
                        player.setTime(restore);
                        restore = 0;
                    }
                }
            }
        });
    }

    private final Runnable hideChrome = () -> {
        if (player != null && player.isPlaying() && !dragging && !loading && activeDrawer == DRAWER_NONE) {
            setChrome(false);
        }
    };

    private final Runnable hideLockOnly = () -> {
        if (locked) fadeView(lockBtn, false);
    };

    private final Runnable hideHudTask = this::hideHud;
    private final Runnable unlockOrientationTask = () -> {
        if (!isDestroyed() && !enteredLandscape) {
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        }
    };

    private void fadeView(View v, boolean show) {
        v.animate().cancel();
        if (show) {
            if (v.getVisibility() != View.VISIBLE) {
                v.setAlpha(0f);
                v.setVisibility(View.VISIBLE);
            }
            v.animate().alpha(1f).setDuration(180).setListener(null).start();
        } else if (v.getVisibility() == View.VISIBLE) {
            v.animate().alpha(0f).setDuration(180).setListener(new AnimatorListenerAdapter() {
                @Override
                public void onAnimationEnd(Animator animation) {
                    v.setVisibility(View.GONE);
                }
            }).start();
        }
    }

    private void setChrome(boolean visible) {
        if (locked) visible = false;
        chromeVisible = visible;
        fadeView(topBar, visible);
        fadeView(bottomBar, visible);
        fadeView(centerControls, visible && !loading && gestureMode == GESTURE_NONE);
        fadeView(lockBtn, visible);
        ui.removeCallbacks(hideChrome);
        ui.removeCallbacks(hideLockOnly);
        if (visible) {
            updateSubtitle();
            ui.postDelayed(hideChrome, 4500);
        }
        updateSubOverlayLayout();
    }

    private void flashLockButton() {
        fadeView(lockBtn, true);
        ui.removeCallbacks(hideLockOnly);
        ui.postDelayed(hideLockOnly, 3000);
    }

    private void toggleLock() {
        locked = !locked;
        lockIcon.setKind(locked ? IconView.LOCK : IconView.UNLOCK);
        lockIcon.setTint(locked ? ACCENT : Color.WHITE);
        if (locked) {
            closeDrawer();
            setChrome(false);
            flashLockButton();
            showTempHud("屏幕已锁定", "点击左侧锁按钮解锁", 1200);
        } else {
            ui.removeCallbacks(hideLockOnly);
            setChrome(true);
            showTempHud("已解除锁定", null, 900);
        }
    }

    private void hideCenterImmediate() {
        centerControls.animate().cancel();
        centerControls.setVisibility(View.GONE);
    }

    private void showLoading(String message) {
        loading = true;
        ui.removeCallbacks(hideHudTask);
        hudSpinner.setVisibility(View.VISIBLE);
        hudBar.setVisibility(View.GONE);
        hudTitle.setText(message);
        hudSub.setVisibility(View.GONE);
        hudBox.setVisibility(View.VISIBLE);
        hudBox.setAlpha(1f);
        if (chromeVisible) hideCenterImmediate();
    }

    private void showHudProgress(String title, int percent) {
        loading = false;
        ui.removeCallbacks(hideHudTask);
        hudSpinner.setVisibility(View.GONE);
        hudTitle.setText(title);
        hudSub.setVisibility(View.GONE);
        hudBar.setVisibility(View.VISIBLE);
        hudBar.setProgress(Math.max(0, Math.min(100, percent)));
        hudBox.setVisibility(View.VISIBLE);
        hudBox.setAlpha(1f);
        hideCenterImmediate();
    }

    private void showHudText(String title, String sub) {
        loading = false;
        ui.removeCallbacks(hideHudTask);
        hudSpinner.setVisibility(View.GONE);
        hudBar.setVisibility(View.GONE);
        hudTitle.setText(title);
        if (sub != null && !sub.isEmpty()) {
            hudSub.setText(sub);
            hudSub.setVisibility(View.VISIBLE);
        } else {
            hudSub.setVisibility(View.GONE);
        }
        hudBox.setVisibility(View.VISIBLE);
        hudBox.setAlpha(1f);
        hideCenterImmediate();
    }

    private void showTempHud(String title, String sub, long delayMs) {
        showHudText(title, sub);
        ui.postDelayed(hideHudTask, delayMs);
    }

    private void hideHud() {
        loading = false;
        ui.removeCallbacks(hideHudTask);
        hudBox.setVisibility(View.GONE);
        if (chromeVisible && !locked && gestureMode == GESTURE_NONE) {
            centerControls.animate().cancel();
            centerControls.setVisibility(View.VISIBLE);
            centerControls.setAlpha(1f);
        }
    }

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            if (player == null || (!foreground && !inPip)) return;
            long duration = Math.max(0, player.getLength());
            long pos = Math.max(0, player.getTime());
            if (loopActive && loopA >= 0 && loopB > loopA + 200 && player.isPlaying() && player.isSeekable() && pos >= loopB) {
                player.setTime(loopA);
                pos = loopA;
            }
            if (!dragging) {
                seek.setProgress(duration == 0 ? 0 : (int) (10000L * pos / duration));
                curTimeView.setText(UiUtils.formatTime(pos));
                totalTimeView.setText(UiUtils.formatTime(duration));
            }
            seek.setEnabled(duration > 0 && player.isSeekable());
            if (player.isPlaying() && SystemClock.elapsedRealtime() - lastSave > 15000) {
                savePosition();
            }
            int playKind = ended ? IconView.REPLAY : player.isPlaying() ? IconView.PAUSE : IconView.PLAY;
            centerPlayIcon.setKind(playKind);
            miniPlayIcon.setKind(playKind);
            if (chromeVisible && !inPip) updateSubtitle();
            renderAiSubtitle(pos);
            long interval = (!"off".equals(aiSubMode) && !aiSubCues.isEmpty()) ? 120L : 350L;
            ui.postDelayed(this, interval);
        }
    };

    private void togglePlayPause() {
        if (player == null || ended) {
            open(0);
            return;
        }
        if (player.isPlaying()) player.pause();
        else player.play();
        setChrome(true);
    }

    private void toggleFullscreen() {
        ui.removeCallbacks(unlockOrientationTask);
        if (isLandscape()) {
            enteredLandscape = false;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT);
            // Release orientation lock shortly after flipping so auto-rotation remains usable.
            ui.postDelayed(unlockOrientationTask, 1500);
            showTempHud("已退出横屏全屏", null, 800);
        } else {
            enteredLandscape = true;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
            showTempHud("横屏全屏播放", null, 800);
        }
        setChrome(true);
    }

    private void cycleScaleMode() {
        scaleMode = (scaleMode + 1) % 3;
        zoom = 1f;
        getPreferences(0).edit().putInt("scaleMode", scaleMode).apply();
        scaleBtn.setText(SCALE_NAMES[scaleMode]);
        resize();
        String desc = scaleMode == SCALE_FIT ? "适应屏幕（完整画面）"
                : scaleMode == SCALE_FILL ? "铺满全屏（无黑边）" : "拉伸填充";
        showTempHud(desc, null, 1000);
        updateSubtitle();
        if (activeDrawer == DRAWER_MORE) populateMoreDrawer();
    }

    private void updateOrientationUi() {
        boolean land = isLandscape();
        fullscreenIcon.setKind(land ? IconView.EXIT_FULLSCREEN : IconView.FULLSCREEN);
        fullscreenBtn.setContentDescription(land ? "退出全屏" : "横屏全屏");
        backIcon.setContentDescription(land && enteredLandscape ? "退出横屏全屏" : "返回资料库");
        updateHeartStyle(info == null ? 0 : info.optLong("favorite"));
        JSONObject milk = info == null ? null : info.optJSONObject("milk");
        updateMilkStyle(milk == null ? 0 : milk.optLong("year"), milk == null ? 0 : milk.optLong("total"));
        applySafeInsets();
        if (activeDrawer != DRAWER_NONE) layoutDrawerPanel();
        stage.post(this::resize);
    }

    private void applySafeInsets() {
        int hPad = dp(isLandscape() ? 20 : 14);
        int topPad = Math.max(dp(10), insetT + dp(6));
        int botPad = Math.max(dp(12), insetB + dp(6));
        topBar.setPadding(hPad + insetL, topPad, hPad + insetR, dp(16));
        bottomBar.setPadding(hPad + insetL, dp(18), hPad + insetR, botPad);
        FrameLayout.LayoutParams lockLp = (FrameLayout.LayoutParams) lockBtn.getLayoutParams();
        lockLp.leftMargin = Math.max(dp(14), insetL + dp(12));
        lockBtn.setLayoutParams(lockLp);
        updateSubOverlayLayout();
    }

    private TextView createPillButton(String text, View.OnClickListener click) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setGravity(Gravity.CENTER);
        tv.setSingleLine(true);
        tv.setPadding(dp(9), dp(6), dp(9), dp(6));
        tv.setBackground(withRipple(roundRect(SURFACE_GLASS, 16, SURFACE_BORDER)));
        tv.setOnClickListener(click);
        return tv;
    }

    private FrameLayout createIconCircle(IconView icon, int sizeDp, int iconSizeDp, int bgColor, int strokeColor, Runnable onClick) {
        FrameLayout box = new FrameLayout(this);
        box.setBackground(withRipple(circleBg(bgColor, strokeColor)));
        box.setClickable(true);
        box.setFocusable(true);
        box.addView(icon, new FrameLayout.LayoutParams(dp(iconSizeDp), dp(iconSizeDp), Gravity.CENTER));
        box.setOnClickListener(v -> onClick.run());
        box.setLayoutParams(new LinearLayout.LayoutParams(dp(sizeDp), dp(sizeDp)));
        return box;
    }

    private Drawable createSeekProgressDrawable() {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(0x45FFFFFF);
        bg.setCornerRadius(dpf(3));
        GradientDrawable fg = new GradientDrawable();
        fg.setColor(ACCENT);
        fg.setCornerRadius(dpf(3));
        ClipDrawable progress = new ClipDrawable(fg, Gravity.START, ClipDrawable.HORIZONTAL);
        LayerDrawable layers = new LayerDrawable(new Drawable[]{bg, progress});
        layers.setId(0, android.R.id.background);
        layers.setId(1, android.R.id.progress);
        int h = dp(4);
        layers.setLayerHeight(0, h);
        layers.setLayerHeight(1, h);
        layers.setLayerGravity(0, Gravity.CENTER_VERTICAL);
        layers.setLayerGravity(1, Gravity.CENTER_VERTICAL);
        return layers;
    }

    private Drawable createSeekThumb() {
        GradientDrawable outer = new GradientDrawable();
        outer.setShape(GradientDrawable.OVAL);
        outer.setColor(0x557386FF);
        outer.setSize(dp(20), dp(20));
        GradientDrawable inner = new GradientDrawable();
        inner.setShape(GradientDrawable.OVAL);
        inner.setColor(Color.WHITE);
        inner.setStroke(dp(3), ACCENT);
        inner.setSize(dp(13), dp(13));
        LayerDrawable thumb = new LayerDrawable(new Drawable[]{outer, inner});
        thumb.setLayerGravity(0, Gravity.CENTER);
        thumb.setLayerGravity(1, Gravity.CENTER);
        return thumb;
    }

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        audioFocus = new PlayerAudioFocus(this, () -> {
            if (player != null && player.isPlaying()) player.pause();
        }, duck -> {
            if (player != null) {
                try {
                    player.setVolume(duck ? 30 : 100);
                } catch (Throwable ignored) {
                }
            }
        });
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        hardware = getPreferences(0).getBoolean("hardware", false);
        scaleMode = Math.max(0, Math.min(2, getPreferences(0).getInt("scaleMode", SCALE_FIT)));

        stage = new FrameLayout(this);
        stage.setBackgroundColor(Color.BLACK);
        stage.setClipChildren(true);
        setContentView(stage);
        stage.post(this::applySystemBars);

        picture = new TextureView(this);
        stage.addView(picture, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT, Gravity.CENTER));
        stage.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if ((r - l) != (or - ol) || (b - t) != (ob - ot)) resize();
        });

        gestureLayer = new View(this);
        stage.addView(gestureLayer, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        buildTopBar();
        buildCenterControls();
        buildLockButton();
        buildHudAndBanner();
        buildSubtitleOverlay();
        buildBottomBar();
        buildDrawer();
        setupGestures();

        stage.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets cut = insets.getInsets(WindowInsets.Type.displayCutout());
                insetL = cut.left;
                insetT = cut.top;
                insetR = cut.right;
                insetB = cut.bottom;
            } else {
                DisplayCutout dc = insets.getDisplayCutout();
                if (dc != null) {
                    insetL = dc.getSafeInsetLeft();
                    insetT = dc.getSafeInsetTop();
                    insetR = dc.getSafeInsetRight();
                    insetB = dc.getSafeInsetBottom();
                }
            }
            applySafeInsets();
            return insets;
        });

        updateOrientationUi();

        currentUrl = (state != null && state.containsKey("url"))
                ? state.getString("url")
                : getIntent().getStringExtra("url");
        if (currentUrl == null || currentUrl.isEmpty()) {
            showHudText("视频地址无效", "请返回资料库重新选择视频");
            return;
        }
        try {
            String seg = Uri.parse(currentUrl).getLastPathSegment();
            id = Long.parseLong(seg);
        } catch (Exception e) {
            showHudText("视频编号无效", "请返回资料库重新选择视频");
            return;
        }

        try {
            ArrayList<String> vlcOpts = new ArrayList<>();
            vlcOpts.add("--file-caching=2000");
            vlcOpts.add("--network-caching=2000");
            engine = new LibVLC(this, vlcOpts);
        } catch (RuntimeException | LinkageError e) {
            showHudText("解码引擎无法启动", e.getClass().getSimpleName());
            return;
        }

        try {
            api = new LibraryApi(currentUrl, getIntent().getStringExtra("cookie"));
            String filter = getIntent().getStringExtra("queue");
            if (filter != null) {
                JSONObject q = new JSONObject(filter);
                q.put("op", "queue");
                api.send(q, v -> {
                    if (!isDestroyed() && v instanceof JSONArray) {
                        playlist = (JSONArray) v;
                        updatePlaylistUi();
                    }
                }, this::notice);
            }
        } catch (Exception e) {
            notice("资料库连接失败");
        }
        long pos = state != null
                ? Math.max(0, state.getLong("position", 0))
                : Math.max(0, getIntent().getLongExtra("startPosMs", 0));
        open(pos);
        loadInfo(pos);
        setChrome(true);
    }

    private void buildTopBar() {
        topBar = new LinearLayout(this);
        topBar.setOrientation(LinearLayout.HORIZONTAL);
        topBar.setGravity(Gravity.CENTER_VERTICAL);
        topBar.setClickable(true);
        topBar.setBackground(new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0xE0050B0E, 0x80050B0E, 0x00050B0E}));

        backIcon = new IconView(this, IconView.BACK, Color.WHITE);
        topBar.addView(createIconCircle(backIcon, 40, 22, SURFACE_GLASS, SURFACE_BORDER, () -> {
            if (isLandscape() && enteredLandscape) toggleFullscreen();
            else finish();
        }));

        LinearLayout titleBox = new LinearLayout(this);
        titleBox.setOrientation(LinearLayout.VERTICAL);
        titleBox.setPadding(dp(12), 0, dp(10), 0);
        titleView = new TextView(this);
        titleView.setTextColor(Color.WHITE);
        titleView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
        titleView.setTypeface(Typeface.DEFAULT_BOLD);
        titleView.setSingleLine(true);
        titleView.setEllipsize(TextUtils.TruncateAt.END);
        titleBox.addView(titleView);

        subtitleView = new TextView(this);
        subtitleView.setTextColor(TEXT_MUTED);
        subtitleView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f);
        subtitleView.setSingleLine(true);
        subtitleView.setEllipsize(TextUtils.TruncateAt.END);
        titleBox.addView(subtitleView);
        topBar.addView(titleBox, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        heartBtn = createPillButton("♡ 喜欢", v -> {
            sync("like", this::updateInfo);
            v.animate().scaleX(1.14f).scaleY(1.14f).setDuration(90)
                    .withEndAction(() -> v.animate().scaleX(1f).scaleY(1f).setDuration(90).start()).start();
            setChrome(true);
        });
        heartBtn.setContentDescription("增加喜欢次数，长按自定义次数");
        heartBtn.setOnLongClickListener(v -> {
            editValue("喜欢次数（0 为不喜欢）", info == null ? "0" : info.optString("favorite"), s -> {
                try {
                    sync("count", this::updateInfo, "value", Long.parseLong(s));
                } catch (NumberFormatException e) {
                    notice("请输入整数");
                }
            });
            return true;
        });
        topBar.addView(heartBtn);

        milkBtn = createPillButton("🥛 牛奶", v -> {
            promptMilk();
            setChrome(true);
        });
        milkBtn.setContentDescription("记录一杯牛奶");
        LinearLayout.LayoutParams milkLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        milkLp.leftMargin = dp(6);
        topBar.addView(milkBtn, milkLp);

        scaleBtn = createPillButton(SCALE_NAMES[scaleMode], v -> {
            cycleScaleMode();
            setChrome(true);
        });
        LinearLayout.LayoutParams scaleLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        scaleLp.leftMargin = dp(8);
        topBar.addView(scaleBtn, scaleLp);

        IconView moreIcon = new IconView(this, IconView.MORE, Color.WHITE);
        FrameLayout moreWrap = createIconCircle(moreIcon, 38, 20, SURFACE_GLASS, SURFACE_BORDER, () -> openDrawer(DRAWER_MORE));
        ((LinearLayout.LayoutParams) moreWrap.getLayoutParams()).leftMargin = dp(8);
        topBar.addView(moreWrap);
        stage.addView(topBar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP));
    }

    private void buildCenterControls() {
        centerControls = new LinearLayout(this);
        centerControls.setOrientation(LinearLayout.HORIZONTAL);
        centerControls.setGravity(Gravity.CENTER);

        centerControls.addView(createIconCircle(new IconView(this, IconView.REW10, Color.WHITE), 48, 24, SURFACE_GLASS, SURFACE_BORDER, () -> {
            jump(-10000);
            showTempHud("«  快退 10 秒", null, 700);
            setChrome(true);
        }));

        centerPlayIcon = new IconView(this, IconView.PLAY, Color.WHITE);
        FrameLayout mainPlayBtn = createIconCircle(centerPlayIcon, 66, 30, 0xCC131B2C, 0xCC7386FF, this::togglePlayPause);
        LinearLayout.LayoutParams plp = (LinearLayout.LayoutParams) mainPlayBtn.getLayoutParams();
        plp.leftMargin = dp(28);
        plp.rightMargin = dp(28);
        centerControls.addView(mainPlayBtn, plp);

        centerControls.addView(createIconCircle(new IconView(this, IconView.FWD10, Color.WHITE), 48, 24, SURFACE_GLASS, SURFACE_BORDER, () -> {
            jump(10000);
            showTempHud("快进 10 秒  »", null, 700);
            setChrome(true);
        }));
        stage.addView(centerControls, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));

        nextEpisodePrompt = new TextView(this);
        nextEpisodePrompt.setText("播放下一集  →");
        nextEpisodePrompt.setTextColor(Color.WHITE);
        nextEpisodePrompt.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
        nextEpisodePrompt.setTypeface(Typeface.DEFAULT_BOLD);
        nextEpisodePrompt.setPadding(dp(20), dp(10), dp(20), dp(10));
        nextEpisodePrompt.setBackground(withRipple(roundRect(ACCENT, 22, 0)));
        nextEpisodePrompt.setVisibility(View.GONE);
        nextEpisodePrompt.setOnClickListener(v -> playNext());
        FrameLayout.LayoutParams nepLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        nepLp.topMargin = dp(74);
        stage.addView(nextEpisodePrompt, nepLp);
    }

    private void buildLockButton() {
        lockIcon = new IconView(this, IconView.UNLOCK, Color.WHITE);
        lockBtn = new FrameLayout(this);
        lockBtn.setBackground(withRipple(circleBg(SURFACE_GLASS, SURFACE_BORDER)));
        lockBtn.setClickable(true);
        lockBtn.setContentDescription("锁定或解锁屏幕");
        lockBtn.addView(lockIcon, new FrameLayout.LayoutParams(dp(20), dp(20), Gravity.CENTER));
        lockBtn.setOnClickListener(v -> toggleLock());
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(dp(42), dp(42), Gravity.START | Gravity.CENTER_VERTICAL);
        lp.leftMargin = dp(16);
        stage.addView(lockBtn, lp);
    }

    private void buildHudAndBanner() {
        hudBox = new LinearLayout(this);
        hudBox.setOrientation(LinearLayout.VERTICAL);
        hudBox.setGravity(Gravity.CENTER_HORIZONTAL);
        hudBox.setPadding(dp(20), dp(13), dp(20), dp(13));
        hudBox.setBackground(roundRect(0xD80A1317, 16, 0x33FFFFFF));
        hudBox.setVisibility(View.GONE);

        hudSpinner = new ProgressBar(this);
        hudSpinner.setIndeterminateTintList(ColorStateList.valueOf(ACCENT));
        hudSpinner.setVisibility(View.GONE);
        LinearLayout.LayoutParams spLp = new LinearLayout.LayoutParams(dp(28), dp(28));
        spLp.bottomMargin = dp(8);
        hudBox.addView(hudSpinner, spLp);

        hudTitle = new TextView(this);
        hudTitle.setTextColor(Color.WHITE);
        hudTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
        hudTitle.setTypeface(Typeface.DEFAULT_BOLD);
        hudTitle.setGravity(Gravity.CENTER);
        hudBox.addView(hudTitle);

        hudSub = new TextView(this);
        hudSub.setTextColor(ACCENT);
        hudSub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        hudSub.setTypeface(Typeface.DEFAULT_BOLD);
        hudSub.setGravity(Gravity.CENTER);
        hudSub.setVisibility(View.GONE);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = dp(3);
        hudBox.addView(hudSub, subLp);

        hudBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        hudBar.setMax(100);
        hudBar.setProgressTintList(ColorStateList.valueOf(ACCENT));
        hudBar.setProgressBackgroundTintList(ColorStateList.valueOf(0x45FFFFFF));
        hudBar.setVisibility(View.GONE);
        LinearLayout.LayoutParams barLp = new LinearLayout.LayoutParams(dp(140), dp(6));
        barLp.topMargin = dp(8);
        hudBox.addView(hudBar, barLp);
        stage.addView(hudBox, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));

        speedBanner = new TextView(this);
        speedBanner.setText("▶▶  2.0× 倍速播放中 · 松手恢复");
        speedBanner.setTextColor(Color.WHITE);
        speedBanner.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        speedBanner.setTypeface(Typeface.DEFAULT_BOLD);
        speedBanner.setPadding(dp(16), dp(7), dp(16), dp(7));
        speedBanner.setBackground(roundRect(0xEB5B6EF5, 20, 0));
        speedBanner.setVisibility(View.GONE);
        FrameLayout.LayoutParams bLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        bLp.topMargin = dp(66);
        stage.addView(speedBanner, bLp);
    }

    private void buildSubtitleOverlay() {
        subBox = new LinearLayout(this);
        subBox.setOrientation(LinearLayout.VERTICAL);
        subBox.setGravity(Gravity.CENTER_HORIZONTAL);
        subBox.setPadding(dp(12), dp(6), dp(12), dp(6));
        subBox.setBackground(roundRect(0xB8080C14, 10, 0));
        subBox.setVisibility(View.GONE);
        subBox.setClickable(false);

        subTransView = new TextView(this);
        subTransView.setTextColor(0xFFFFF6D6);
        subTransView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
        subTransView.setTypeface(Typeface.DEFAULT_BOLD);
        subTransView.setGravity(Gravity.CENTER);
        subTransView.setShadowLayer(4f, 0f, 1.5f, 0xE6000000);
        subTransView.setVisibility(View.GONE);
        subBox.addView(subTransView);

        subOrigView = new TextView(this);
        subOrigView.setTextColor(0xFFCBD5E1);
        subOrigView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        subOrigView.setGravity(Gravity.CENTER);
        subOrigView.setShadowLayer(3f, 0f, 1f, 0xE6000000);
        subOrigView.setVisibility(View.GONE);
        LinearLayout.LayoutParams oLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        oLp.topMargin = dp(2);
        subBox.addView(subOrigView, oLp);

        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        lp.leftMargin = dp(18);
        lp.rightMargin = dp(18);
        lp.bottomMargin = dp(94);
        stage.addView(subBox, lp);
    }

    private void updateSubOverlayLayout() {
        if (subBox == null) return;
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) subBox.getLayoutParams();
        int targetBottom;
        if (inPip) {
            targetBottom = dp(6);
            subTransView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f);
            subOrigView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 9f);
        } else {
            targetBottom = (chromeVisible ? dp(94) : dp(18)) + insetB;
            subTransView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f);
            subOrigView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        }
        int side = dp(inPip ? 6 : 18) + Math.max(insetL, insetR);
        if (lp.bottomMargin != targetBottom || lp.leftMargin != side || lp.rightMargin != side) {
            lp.bottomMargin = targetBottom;
            lp.leftMargin = side;
            lp.rightMargin = side;
            subBox.setLayoutParams(lp);
        }
    }

    private static List<SubtitleOverlayHelper.Cue> parseSubtitleCues(JSONArray arr) {
        if (arr == null || arr.length() == 0) return Collections.emptyList();
        List<SubtitleOverlayHelper.Cue> list = new ArrayList<>(arr.length());
        for (int i = 0; i < arr.length(); i++) {
            JSONObject obj = arr.optJSONObject(i);
            if (obj == null) continue;
            long sMs = Math.round(obj.optDouble("s", 0.0) * 1000.0);
            long eMs = Math.round(obj.optDouble("e", 0.0) * 1000.0);
            list.add(new SubtitleOverlayHelper.Cue(sMs, eMs, obj.optString("o", ""), obj.optString("t", "")));
        }
        return SubtitleOverlayHelper.sortCues(list);
    }

    private void renderAiSubtitle(long posMs) {
        if (subBox == null) return;
        if ("off".equals(aiSubMode) || aiSubCues.isEmpty()) {
            if (subBox.getVisibility() != View.GONE) subBox.setVisibility(View.GONE);
            lastSubTop = "";
            lastSubBot = "";
            return;
        }
        SubtitleOverlayHelper.Cue cue = SubtitleOverlayHelper.findCueAt(aiSubCues, posMs);
        String[] lines = SubtitleOverlayHelper.formatLines(cue, aiSubMode);
        String top = lines[0];
        String bot = lines[1];
        if (top.equals(lastSubTop) && bot.equals(lastSubBot)) return;
        lastSubTop = top;
        lastSubBot = bot;
        if (top.isEmpty() && bot.isEmpty()) {
            subBox.setVisibility(View.GONE);
            return;
        }
        subTransView.setText(top);
        subTransView.setVisibility(top.isEmpty() ? View.GONE : View.VISIBLE);
        subOrigView.setText(bot);
        subOrigView.setVisibility(bot.isEmpty() ? View.GONE : View.VISIBLE);
        subBox.setVisibility(View.VISIBLE);
    }

    private void applySubResponse(Object value) {
        if (!(value instanceof JSONObject)) return;
        JSONObject obj = (JSONObject) value;
        aiSubSeq = obj.optInt("seq", aiSubSeq);
        aiSubComplete = obj.optBoolean("complete", aiSubComplete);
        aiSubActive = obj.optBoolean("active", aiSubActive);
        aiSubStatus = obj.optString("status", aiSubStatus);
        JSONArray cuesArr = obj.optJSONArray("cues");
        if (cuesArr != null) {
            aiSubCues = parseSubtitleCues(cuesArr);
        }
        String err = obj.optString("error", "");
        if (!err.isEmpty() && "error".equals(aiSubStatus)) {
            notice(err);
        }
        if (player != null) {
            renderAiSubtitle(Math.max(0L, player.getTime()));
        }
        if (activeDrawer == DRAWER_MORE) {
            populateMoreDrawer();
        }
    }

    private final Runnable subPollRunnable = new Runnable() {
        @Override
        public void run() {
            if (isDestroyed() || (!foreground && !inPip) || api == null) return;
            if ("off".equals(aiSubMode) || aiSubComplete) return;
            final long gen = videoGeneration;
            double posSec = player == null ? 0.0 : Math.max(0L, player.getTime()) / 1000.0;
            String path = "/subtitles/" + id + "?since=" + aiSubSeq + "&pos=" + String.format(Locale.ROOT, "%.1f", posSec);
            api.getJson(path, v -> {
                if (gen != videoGeneration || isDestroyed() || "off".equals(aiSubMode)) return;
                applySubResponse(v);
                if (!aiSubComplete && !"error".equals(aiSubStatus) && (foreground || inPip)) {
                    ui.postDelayed(subPollRunnable, 1200L);
                }
            }, err -> {
                if (gen == videoGeneration && !isDestroyed() && !"off".equals(aiSubMode) && (foreground || inPip)) {
                    ui.postDelayed(subPollRunnable, 2500L);
                }
            });
        }
    };

    private void scheduleSubPoll() {
        ui.removeCallbacks(subPollRunnable);
        if (!"off".equals(aiSubMode) && !aiSubComplete && api != null && (foreground || inPip)) {
            ui.postDelayed(subPollRunnable, 1200L);
        }
    }

    private void stopAiSubtitles(boolean notifyServer) {
        ui.removeCallbacks(subPollRunnable);
        boolean wasActive = aiSubActive;
        aiSubMode = "off";
        aiSubActive = false;
        aiSubStatus = "idle";
        lastSubTop = "";
        lastSubBot = "";
        if (subBox != null) subBox.setVisibility(View.GONE);
        if (notifyServer && wasActive && api != null) {
            api.sendFireAndForget(LibraryApi.args("op", "sub_stop", "id", id));
        }
    }

    private void resetAiSubtitles(boolean notifyServer) {
        stopAiSubtitles(notifyServer);
        aiSubCues = Collections.emptyList();
        aiSubSeq = 0;
        aiSubComplete = false;
    }

    private void setAiSubMode(String mode) {
        String next = (mode == null || mode.isEmpty()) ? "off" : mode;
        if ("off".equals(next)) {
            stopAiSubtitles(true);
            showTempHud("已关闭 AI 字幕", null, 800);
            if (activeDrawer == DRAWER_MORE) populateMoreDrawer();
            return;
        }
        aiSubMode = next;
        lastSubTop = "";
        lastSubBot = "";
        if (aiSubComplete && !aiSubCues.isEmpty()) {
            if (player != null) renderAiSubtitle(Math.max(0L, player.getTime()));
            showTempHud("AI 字幕：" + aiSubModeLabel(next), "使用本地缓存", 900);
            if (activeDrawer == DRAWER_MORE) populateMoreDrawer();
            return;
        }
        if (api == null) {
            notice("尚未连接电脑端资料库");
            return;
        }
        double posSec = player == null ? 0.0 : Math.max(0L, player.getTime()) / 1000.0;
        aiSubStatus = "starting";
        if (activeDrawer == DRAWER_MORE) populateMoreDrawer();
        final long gen = videoGeneration;
        JSONObject data = LibraryApi.args("op", "sub_start", "id", id, "position", posSec, "mode", next);
        api.send(data, v -> {
            if (gen != videoGeneration || isDestroyed() || "off".equals(aiSubMode)) return;
            applySubResponse(v);
            showTempHud("AI 字幕：" + aiSubModeLabel(next), aiSubComplete ? "使用本地缓存" : "电脑端实时识别中…", 1100);
            scheduleSubPoll();
        }, err -> {
            if (gen != videoGeneration || isDestroyed()) return;
            aiSubMode = "off";
            aiSubActive = false;
            aiSubStatus = "idle";
            if (subBox != null) subBox.setVisibility(View.GONE);
            notice(err);
            if (activeDrawer == DRAWER_MORE) populateMoreDrawer();
        });
    }

    private void notifySubSeek(long targetMs) {
        if ("off".equals(aiSubMode) || aiSubComplete || api == null) return;
        sync("sub_seek", null, "position", Math.max(0L, targetMs) / 1000.0);
        scheduleSubPoll();
    }

    private static String aiSubModeLabel(String mode) {
        if ("bilingual".equals(mode)) return "双语";
        if ("translated".equals(mode)) return "仅中文";
        if ("original".equals(mode)) return "仅原文";
        return "关闭";
    }

    private String aiSubStatusBadge() {
        if ("off".equals(aiSubMode)) {
            return aiSubComplete ? "有缓存" : "已关闭";
        }
        if (aiSubComplete) return aiSubModeLabel(aiSubMode) + " · 已缓存";
        if ("starting".equals(aiSubStatus) || "running".equals(aiSubStatus)) {
            return aiSubModeLabel(aiSubMode) + " · 识别中";
        }
        if ("error".equals(aiSubStatus)) return "出错";
        return aiSubModeLabel(aiSubMode);
    }

    private void buildBottomBar() {
        bottomBar = new LinearLayout(this);
        bottomBar.setOrientation(LinearLayout.VERTICAL);
        bottomBar.setClickable(true);
        bottomBar.setBackground(new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0x00050B0E, 0x99050B0E, 0xEE050B0E}));

        LinearLayout progressRow = new LinearLayout(this);
        progressRow.setOrientation(LinearLayout.HORIZONTAL);
        progressRow.setGravity(Gravity.CENTER_VERTICAL);

        curTimeView = new TextView(this);
        curTimeView.setText("00:00");
        curTimeView.setTextColor(Color.WHITE);
        curTimeView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        curTimeView.setTypeface(Typeface.MONOSPACE);
        progressRow.addView(curTimeView);

        seek = new MarkerSeekBar(this);
        seek.setMax(10000);
        seek.setSplitTrack(false);
        seek.setProgressDrawable(createSeekProgressDrawable());
        seek.setThumb(createSeekThumb());
        seek.setPadding(dp(12), dp(8), dp(12), dp(8));
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onStartTrackingTouch(SeekBar s) {
                dragging = true;
                ui.removeCallbacks(hideChrome);
            }

            @Override
            public void onProgressChanged(SeekBar s, int value, boolean user) {
                if (user && player != null && player.getLength() > 0) {
                    long target = player.getLength() * value / 10000L;
                    curTimeView.setText(UiUtils.formatTime(target));
                    showHudText(UiUtils.formatTime(target) + " / " + UiUtils.formatTime(player.getLength()), null);
                }
            }

            @Override
            public void onStopTrackingTouch(SeekBar s) {
                if (player != null && player.isSeekable() && player.getLength() > 0) {
                    long targetMs = player.getLength() * s.getProgress() / 10000L;
                    player.setTime(targetMs);
                    notifySubSeek(targetMs);
                }
                dragging = false;
                hideHud();
                setChrome(true);
            }
        });
        LinearLayout.LayoutParams seekLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        seekLp.leftMargin = dp(4);
        seekLp.rightMargin = dp(4);
        progressRow.addView(seek, seekLp);

        totalTimeView = new TextView(this);
        totalTimeView.setText("00:00");
        totalTimeView.setTextColor(TEXT_MUTED);
        totalTimeView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        totalTimeView.setTypeface(Typeface.MONOSPACE);
        progressRow.addView(totalTimeView);
        bottomBar.addView(progressRow);

        LinearLayout actionRow = new LinearLayout(this);
        actionRow.setOrientation(LinearLayout.HORIZONTAL);
        actionRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams arLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        arLp.topMargin = dp(4);

        miniPlayIcon = new IconView(this, IconView.PLAY, Color.WHITE);
        actionRow.addView(createIconCircle(miniPlayIcon, 38, 19, 0x00000000, 0, this::togglePlayPause));

        nextBtn = createIconCircle(new IconView(this, IconView.NEXT, Color.WHITE), 38, 19, 0x00000000, 0, this::playNext);
        nextBtn.setVisibility(View.GONE);
        ((LinearLayout.LayoutParams) nextBtn.getLayoutParams()).leftMargin = dp(4);
        actionRow.addView(nextBtn);

        actionRow.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1f));

        speedBtn = createPillButton(UiUtils.formatSpeed(speed), v -> openDrawer(DRAWER_SPEED));
        actionRow.addView(speedBtn);

        markerBtn = createPillButton("标记", v -> openDrawer(DRAWER_MARKERS));
        LinearLayout.LayoutParams mkLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        mkLp.leftMargin = dp(6);
        actionRow.addView(markerBtn, mkLp);

        playlistBtn = createPillButton("选集", v -> openDrawer(DRAWER_PLAYLIST));
        LinearLayout.LayoutParams plLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        plLp.leftMargin = dp(6);
        actionRow.addView(playlistBtn, plLp);

        fullscreenIcon = new IconView(this, IconView.FULLSCREEN, Color.WHITE);
        fullscreenBtn = createIconCircle(fullscreenIcon, 38, 19, SURFACE_GLASS, SURFACE_BORDER, this::toggleFullscreen);
        ((LinearLayout.LayoutParams) fullscreenBtn.getLayoutParams()).leftMargin = dp(8);
        actionRow.addView(fullscreenBtn);

        bottomBar.addView(actionRow, arLp);
        stage.addView(bottomBar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM));
    }

    private void buildDrawer() {
        drawerOverlay = new FrameLayout(this);
        drawerOverlay.setBackgroundColor(0x78000000);
        drawerOverlay.setVisibility(View.GONE);
        drawerOverlay.setClickable(true);
        drawerOverlay.setOnClickListener(v -> closeDrawer());

        drawerPanel = new LinearLayout(this);
        drawerPanel.setOrientation(LinearLayout.VERTICAL);
        drawerPanel.setClickable(true);

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(18), dp(14), dp(12), dp(12));

        drawerTitleView = new TextView(this);
        drawerTitleView.setTextColor(Color.WHITE);
        drawerTitleView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f);
        drawerTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        header.addView(drawerTitleView, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        TextView closeBtn = new TextView(this);
        closeBtn.setText("✕");
        closeBtn.setTextColor(TEXT_MUTED);
        closeBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f);
        closeBtn.setPadding(dp(10), dp(4), dp(10), dp(4));
        closeBtn.setOnClickListener(v -> closeDrawer());
        header.addView(closeBtn);
        drawerPanel.addView(header);

        View divider = new View(this);
        divider.setBackgroundColor(0x20FFFFFF);
        drawerPanel.addView(divider, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(1))));

        drawerScroll = new ScrollView(this);
        drawerBody = new LinearLayout(this);
        drawerBody.setOrientation(LinearLayout.VERTICAL);
        drawerBody.setPadding(dp(14), dp(10), dp(14), dp(20));
        drawerScroll.addView(drawerBody);
        drawerPanel.addView(drawerScroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        drawerList = new ListView(this);
        drawerList.setDivider(new ColorDrawable(Color.TRANSPARENT));
        drawerList.setDividerHeight(dp(8));
        drawerList.setPadding(dp(14), dp(10), dp(14), dp(20));
        drawerList.setClipToPadding(false);
        drawerList.setVisibility(View.GONE);
        drawerPanel.addView(drawerList, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        drawerOverlay.addView(drawerPanel);
        stage.addView(drawerOverlay, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void layoutDrawerPanel() {
        boolean land = isLandscape();
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(DRAWER_BG);
        bg.setStroke(Math.max(1, dp(1)), 0x26FFFFFF);
        float r = dpf(18);
        FrameLayout.LayoutParams lp;
        if (land) {
            bg.setCornerRadii(new float[]{r, r, 0, 0, 0, 0, r, r});
            int panelW = Math.min(dp(330), (int) (getResources().getDisplayMetrics().widthPixels * 0.44f));
            lp = new FrameLayout.LayoutParams(panelW + insetR, ViewGroup.LayoutParams.MATCH_PARENT, Gravity.END);
            drawerPanel.setPadding(0, Math.max(dp(6), insetT), insetR, Math.max(dp(6), insetB));
        } else {
            bg.setCornerRadii(new float[]{r, r, r, r, 0, 0, 0, 0});
            int panelH = (int) (getResources().getDisplayMetrics().heightPixels * 0.56f);
            lp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, panelH, Gravity.BOTTOM);
            drawerPanel.setPadding(insetL, 0, insetR, Math.max(dp(10), insetB));
        }
        drawerPanel.setBackground(bg);
        drawerPanel.setLayoutParams(lp);
    }

    private void openDrawer(int which) {
        if (locked) return;
        activeDrawer = which;
        ui.removeCallbacks(hideChrome);
        layoutDrawerPanel();
        drawerBody.removeAllViews();
        boolean useList = (which == DRAWER_PLAYLIST && playlist.length() > 0);
        drawerScroll.setVisibility(useList ? View.GONE : View.VISIBLE);
        drawerList.setVisibility(useList ? View.VISIBLE : View.GONE);
        if (which == DRAWER_SPEED) {
            drawerTitleView.setText("播放速度");
            populateSpeedDrawer();
        } else if (which == DRAWER_PLAYLIST) {
            drawerTitleView.setText("播放列表" + (playlist.length() > 0 ? " (" + playlist.length() + ")" : ""));
            populatePlaylistDrawer();
        } else if (which == DRAWER_MARKERS) {
            drawerTitleView.setText("片段标记");
            populateMarkersDrawer();
        } else if (which == DRAWER_MORE) {
            drawerTitleView.setText("播放与资料设置");
            populateMoreDrawer();
        }
        drawerOverlay.animate().cancel();
        drawerOverlay.setVisibility(View.VISIBLE);
        drawerOverlay.setAlpha(0f);
        drawerOverlay.animate().alpha(1f).setDuration(170).setListener(null).start();
        if (!useList) drawerScroll.scrollTo(0, 0);
    }

    private void closeDrawer() {
        if (activeDrawer == DRAWER_NONE) return;
        activeDrawer = DRAWER_NONE;
        drawerOverlay.animate().cancel();
        drawerOverlay.animate().alpha(0f).setDuration(150).setListener(new AnimatorListenerAdapter() {
            @Override
            public void onAnimationEnd(Animator animation) {
                if (activeDrawer == DRAWER_NONE) drawerOverlay.setVisibility(View.GONE);
            }
        }).start();
        applySystemBars();
        if (chromeVisible) {
            ui.removeCallbacks(hideChrome);
            ui.postDelayed(hideChrome, 4000);
        }
    }

    private void addDrawerItem(String label, String badge, boolean active, Runnable action) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(14), dp(13), dp(14), dp(13));
        row.setBackground(withRipple(roundRect(active ? 0x337386FF : 0x14FFFFFF, 12, active ? 0x887386FF : 0)));

        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextColor(active ? ACCENT : Color.WHITE);
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
        if (active) tv.setTypeface(Typeface.DEFAULT_BOLD);
        row.addView(tv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        if (badge != null && !badge.isEmpty()) {
            TextView b = new TextView(this);
            b.setText(badge);
            b.setTextColor(active ? ACCENT : TEXT_MUTED);
            b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            row.addView(b);
        }
        row.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(8);
        drawerBody.addView(row, lp);
    }

    private void populateSpeedDrawer() {
        float[] rates = {0.5f, 0.75f, 1.0f, 1.25f, 1.5f, 2.0f, 2.5f, 3.0f};
        for (float r : rates) {
            boolean active = Math.abs(speed - r) < 0.01f;
            addDrawerItem(UiUtils.formatSpeed(r) + (Math.abs(r - 1f) < 0.01f ? "  正常速度" : ""),
                    active ? "当前" : "", active, () -> {
                        speed = r;
                        if (player != null && !holding) player.setRate(speed);
                        speedBtn.setText(UiUtils.formatSpeed(speed));
                        speedBtn.setTextColor(Math.abs(speed - 1f) > 0.01f ? ACCENT : Color.WHITE);
                        updateSubtitle();
                        closeDrawer();
                        showTempHud("播放速度  " + UiUtils.formatSpeed(speed), null, 900);
                    });
        }
    }

    private void populatePlaylistDrawer() {
        if (playlist.length() == 0) {
            drawerList.setVisibility(View.GONE);
            drawerScroll.setVisibility(View.VISIBLE);
            TextView empty = new TextView(this);
            empty.setText("当前播放列表为空");
            empty.setTextColor(TEXT_MUTED);
            empty.setPadding(dp(8), dp(24), dp(8), dp(24));
            empty.setGravity(Gravity.CENTER);
            drawerBody.addView(empty);
            return;
        }
        final int activeIdx = currentPlaylistIndex();
        drawerList.setAdapter(new BaseAdapter() {
            @Override
            public int getCount() {
                return playlist.length();
            }

            @Override
            public Object getItem(int position) {
                return playlist.optJSONObject(position);
            }

            @Override
            public long getItemId(int position) {
                JSONObject obj = playlist.optJSONObject(position);
                return obj == null ? position : obj.optLong("id", position);
            }

            @Override
            public View getView(int position, View convertView, ViewGroup parent) {
                LinearLayout row;
                TextView title;
                TextView badge;
                if (convertView == null) {
                    row = new LinearLayout(Player.this);
                    row.setOrientation(LinearLayout.HORIZONTAL);
                    row.setGravity(Gravity.CENTER_VERTICAL);
                    row.setPadding(dp(14), dp(13), dp(14), dp(13));
                    title = new TextView(Player.this);
                    title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
                    title.setSingleLine(true);
                    title.setEllipsize(TextUtils.TruncateAt.END);
                    row.addView(title, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
                    badge = new TextView(Player.this);
                    badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
                    badge.setPadding(dp(8), 0, 0, 0);
                    row.addView(badge);
                    row.setTag(new TextView[]{title, badge});
                } else {
                    row = (LinearLayout) convertView;
                    TextView[] holder = (TextView[]) row.getTag();
                    title = holder[0];
                    badge = holder[1];
                }
                JSONObject entry = playlist.optJSONObject(position);
                boolean active = entry != null && entry.optLong("id") == id;
                row.setBackground(withRipple(roundRect(active ? 0x337386FF : 0x14FFFFFF, 12, active ? 0x887386FF : 0)));
                title.setText((position + 1) + ".  " + (entry == null ? "" : entry.optString("name")));
                title.setTextColor(active ? ACCENT : Color.WHITE);
                title.setTypeface(active ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
                badge.setText(active ? "播放中" : "");
                badge.setTextColor(active ? ACCENT : TEXT_MUTED);
                badge.setVisibility(active ? View.VISIBLE : View.GONE);
                return row;
            }
        });
        drawerList.setOnItemClickListener((parent, view, position, itemId) -> {
            closeDrawer();
            switchTo(position);
        });
        if (activeIdx > 1) {
            drawerList.post(() -> drawerList.setSelection(Math.max(0, activeIdx - 1)));
        }
    }

    private void populateMarkersDrawer() {
        drawerBody.removeAllViews();
        if (info == null || player == null) {
            TextView tip = new TextView(this);
            tip.setText("视频信息加载中…");
            tip.setTextColor(TEXT_MUTED);
            tip.setPadding(dp(8), dp(20), dp(8), dp(20));
            tip.setGravity(Gravity.CENTER);
            drawerBody.addView(tip);
            return;
        }
        long nowMs = Math.max(0, player.getTime());
        addDrawerItem("＋  在当前时刻 (" + UiUtils.formatTime(nowMs) + ") 添加标记", "打点", true, () -> {
            double pos = Math.max(0, player.getTime()) / 1000.0;
            editValue("标记名称（可留空）", "", s -> sync("marker", this::updateInfo, "position", pos, "title", s));
        });
        JSONArray list = info.optJSONArray("markers");
        if (list == null || list.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("暂无片段标记");
            empty.setTextColor(TEXT_MUTED);
            empty.setPadding(dp(8), dp(20), dp(8), dp(20));
            empty.setGravity(Gravity.CENTER);
            drawerBody.addView(empty);
            return;
        }
        for (int i = 0; i < list.length(); i++) {
            JSONObject m = list.optJSONObject(i);
            if (m == null) continue;
            long tMs = (long) (1000 * m.optDouble("time"));
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(12), dp(10), dp(8), dp(10));
            row.setBackground(roundRect(0x14FFFFFF, 12, 0));

            TextView badge = new TextView(this);
            badge.setText(UiUtils.formatTime(tMs));
            badge.setTextColor(ACCENT);
            badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
            badge.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
            badge.setPadding(0, 0, dp(10), 0);
            row.addView(badge);

            TextView name = new TextView(this);
            String mt = m.optString("title");
            name.setText(mt.isEmpty() ? "未命名标记" : mt);
            name.setTextColor(Color.WHITE);
            name.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
            name.setSingleLine(true);
            name.setEllipsize(TextUtils.TruncateAt.END);
            row.addView(name, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

            TextView del = new TextView(this);
            del.setText("删除");
            del.setTextColor(CORAL);
            del.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            del.setPadding(dp(10), dp(6), dp(8), dp(6));
            del.setOnClickListener(v -> sync("unmark", this::updateInfo, "marker", m));
            row.addView(del);

            row.setOnClickListener(v -> {
                if (player != null && player.isSeekable()) {
                    player.setTime(tMs);
                    if (!player.isPlaying()) player.play();
                }
                closeDrawer();
                showTempHud("已跳转到  " + UiUtils.formatTime(tMs), mt, 900);
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = dp(8);
            drawerBody.addView(row, lp);
        }
    }

    private void populateMoreDrawer() {
        drawerBody.removeAllViews();
        JSONObject milk = info == null ? null : info.optJSONObject("milk");
        long my = milk == null ? 0 : milk.optLong("year");
        long mt = milk == null ? 0 : milk.optLong("total");
        addDrawerItem("🥛 记录一杯牛奶", mt > 0 ? ("本年 " + my + " / 总 " + mt) : "弹窗确认", mt > 0, () -> {
            closeDrawer();
            promptMilk();
        });

        // A-B Segment Loop Controls
        String loopSummary = (loopA >= 0 ? UiUtils.formatTime(loopA) : "--:--")
                + " → " + (loopB >= 0 ? UiUtils.formatTime(loopB) : "--:--");
        addDrawerItem(loopActive ? "🔁 A-B 循环中（点击暂停）" : "🔁 开启 A-B 片段循环", loopSummary, loopActive, () -> {
            if (loopActive) {
                loopActive = false;
                updateSubtitle();
                populateMoreDrawer();
                showTempHud("已暂停 A-B 循环", null, 800);
            } else if (loopA >= 0 && loopB > loopA + 200) {
                loopActive = true;
                if (player != null && player.isSeekable()) {
                    long cur = player.getTime();
                    if (cur < loopA || cur >= loopB) player.setTime(loopA);
                }
                updateSubtitle();
                populateMoreDrawer();
                showTempHud("已开启 A-B 循环", loopSummary, 1000);
            } else {
                notice("请先在下方设置有效的 A 点和 B 点（B 需晚于 A）");
            }
        });
        LinearLayout abRow = new LinearLayout(this);
        abRow.setOrientation(LinearLayout.HORIZONTAL);
        abRow.setGravity(Gravity.CENTER_VERTICAL);
        TextView btnA = createPillButton("设 A 点" + (loopA >= 0 ? " " + UiUtils.formatTime(loopA) : ""), v -> {
            if (player == null || player.getLength() <= 0) return;
            loopA = Math.max(0, player.getTime());
            if (loopB >= 0 && loopB <= loopA + 200) {
                loopB = -1;
                loopActive = false;
            }
            updateSeekLoop();
            populateMoreDrawer();
            showTempHud("已设 A 点  " + UiUtils.formatTime(loopA), null, 800);
        });
        TextView btnB = createPillButton("设 B 点" + (loopB >= 0 ? " " + UiUtils.formatTime(loopB) : ""), v -> {
            if (player == null || player.getLength() <= 0) return;
            long dur = player.getLength();
            long maxB = Math.max(0, dur - 150);
            long t = Math.min(maxB, Math.max(0, player.getTime()));
            if (loopA >= 0 && t <= loopA + 200) {
                notice("B 点必须晚于 A 点");
                return;
            }
            loopB = t;
            if (loopA >= 0 && loopB > loopA + 200) {
                loopActive = true;
            }
            updateSeekLoop();
            updateSubtitle();
            populateMoreDrawer();
            showTempHud("已设 B 点  " + UiUtils.formatTime(loopB), loopActive ? "已自动开启 A-B 循环" : null, 900);
        });
        TextView btnClr = createPillButton("清除", v -> {
            clearLoop();
            populateMoreDrawer();
            showTempHud("已清除 A-B 循环", null, 700);
        });
        LinearLayout.LayoutParams abLp1 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        LinearLayout.LayoutParams abLp2 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        abLp2.leftMargin = dp(6);
        LinearLayout.LayoutParams abLp3 = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        abLp3.leftMargin = dp(6);
        abRow.addView(btnA, abLp1);
        abRow.addView(btnB, abLp2);
        abRow.addView(btnClr, abLp3);
        LinearLayout.LayoutParams abWrapLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        abWrapLp.bottomMargin = dp(10);
        drawerBody.addView(abRow, abWrapLp);

        // AI Real-time Subtitles Controls
        addDrawerItem("✨ AI 实时字幕与翻译", aiSubStatusBadge(), !"off".equals(aiSubMode), () -> {
            setAiSubMode("off".equals(aiSubMode) ? "bilingual" : "off");
        });
        LinearLayout subRow = new LinearLayout(this);
        subRow.setOrientation(LinearLayout.HORIZONTAL);
        subRow.setGravity(Gravity.CENTER_VERTICAL);
        String[][] subModes = {
                {"off", "关闭"},
                {"bilingual", "双语"},
                {"translated", "仅中文"},
                {"original", "仅原文"},
        };
        for (int i = 0; i < subModes.length; i++) {
            final String mKey = subModes[i][0];
            boolean sel = mKey.equals(aiSubMode);
            TextView pill = createPillButton(subModes[i][1], v -> setAiSubMode(mKey));
            if (sel) {
                pill.setTextColor(ACCENT);
                pill.setBackground(withRipple(roundRect(0x337386FF, 16, 0x887386FF)));
            }
            LinearLayout.LayoutParams sLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            if (i > 0) sLp.leftMargin = dp(6);
            subRow.addView(pill, sLp);
        }
        LinearLayout.LayoutParams subWrapLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        subWrapLp.bottomMargin = dp(10);
        drawerBody.addView(subRow, subWrapLp);

        if (Build.VERSION.SDK_INT >= 26) {
            addDrawerItem("画中画小窗播放", "PiP", false, () -> {
                closeDrawer();
                enterPipIfPlaying(true);
            });
        }
        addDrawerItem(isLandscape() ? "退出横屏全屏" : "切换横屏全屏", isLandscape() ? "当前横屏" : "当前竖屏", isLandscape(), () -> {
            closeDrawer();
            toggleFullscreen();
        });
        addDrawerItem("画面显示模式", SCALE_NAMES[scaleMode], scaleMode != SCALE_FIT, this::cycleScaleMode);
        if (Math.abs(zoom - 1f) > 0.02f) {
            addDrawerItem("重置画面缩放", Math.round(zoom * 100) + "% → 100%", true, () -> {
                zoom = 1f;
                resize();
                updateSubtitle();
                closeDrawer();
                showTempHud("画面缩放已重置", null, 800);
            });
        }
        addDrawerItem("解码方式（点击切换）", hardware ? "硬件解码" : "软件解码", false, () -> {
            hardware = !hardware;
            getPreferences(0).edit().putBoolean("hardware", hardware).apply();
            closeDrawer();
            showTempHud(hardware ? "已切换硬件解码" : "已切换软件解码", "正在重新加载…", 1200);
            open(player == null ? 0 : Math.max(0, player.getTime()));
        });
        String curState = info == null ? "未学" : info.optString("state", "未学");
        addDrawerItem("编辑笔记与学习状态", curState, false, () -> {
            if (info == null) return;
            closeDrawer();
            promptNotesAndState();
        });
        addDrawerItem("编辑视频标签", "", false, () -> {
            if (info == null) return;
            closeDrawer();
            JSONArray tags = info.optJSONArray("tags");
            StringBuilder val = new StringBuilder();
            if (tags != null) {
                for (int i = 0; i < tags.length(); i++) {
                    if (i > 0) val.append("，");
                    val.append(tags.optString(i));
                }
            }
            editValue("标签（逗号分隔）", val.toString(), s ->
                    sync("tags", this::updateInfo, "tags", new JSONArray(Arrays.asList(s.split("[,，、;；]")))));
        });
        addDrawerItem("当前画面设为封面", "", false, () -> {
            closeDrawer();
            saveCover();
        });
        addDrawerItem("视频详情与下载", "", false, () -> {
            closeDrawer();
            setResult(RESULT_OK, new Intent().putExtra("details", String.valueOf(id)));
            finish();
        });
        addDrawerItem("返回资料库", "", false, this::finish);
    }

    private float readCurrentBrightness() {
        float winBrightness = getWindow().getAttributes().screenBrightness;
        if (winBrightness >= 0f && winBrightness <= 1f) return winBrightness;
        int raw = Settings.System.getInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 127);
        float maxScale = raw > 1023 ? 4095f : (raw > 255 ? 1023f : 255f);
        return Math.max(0.03f, Math.min(1f, raw / maxScale));
    }

    private void setupGestures() {
        GestureDetector gestures = new GestureDetector(this, new GestureDetector.SimpleOnGestureListener() {
            @Override
            public boolean onDown(MotionEvent e) {
                gestureMode = GESTURE_NONE;
                startBrightness = readCurrentBrightness();
                startVolume = audioFocus.manager().getStreamVolume(AudioManager.STREAM_MUSIC);
                seekStartPos = player == null ? 0 : Math.max(0, player.getTime());
                seekTargetPos = seekStartPos;
                seekDuration = player == null ? 0 : Math.max(0, player.getLength());
                return true;
            }

            @Override
            public boolean onScroll(MotionEvent a, MotionEvent b, float dx, float dy) {
                if (locked || holding || activeDrawer != DRAWER_NONE || a == null || b.getPointerCount() != 1) {
                    return false;
                }
                float totalX = b.getX() - a.getX();
                float totalY = a.getY() - b.getY();
                if (gestureMode == GESTURE_NONE) {
                    int slop = dp(20);
                    if (Math.abs(totalX) >= slop && Math.abs(totalX) > 1.3f * Math.abs(totalY)) {
                        if (player != null && player.isSeekable() && seekDuration > 0) {
                            gestureMode = GESTURE_SEEK;
                            dragging = true;
                            ui.removeCallbacks(hideChrome);
                        } else {
                            return false;
                        }
                    } else if (Math.abs(totalY) >= slop && Math.abs(totalY) > 1.3f * Math.abs(totalX)) {
                        gestureMode = a.getX() < stage.getWidth() / 2f ? GESTURE_BRIGHTNESS : GESTURE_VOLUME;
                    } else {
                        return false;
                    }
                }
                if (gestureMode == GESTURE_SEEK) {
                    long span = Math.min(seekDuration, Math.max(60000L, Math.min(180000L, seekDuration / 3)));
                    long delta = (long) (totalX / Math.max(1f, stage.getWidth()) * span);
                    seekTargetPos = Math.max(0, Math.min(seekDuration, seekStartPos + delta));
                    long diff = seekTargetPos - seekStartPos;
                    String sign = diff >= 0 ? "+" : "−";
                    showHudText(UiUtils.formatTime(seekTargetPos) + " / " + UiUtils.formatTime(seekDuration),
                            sign + UiUtils.formatTime(Math.abs(diff)));
                    seek.setProgress(seekDuration == 0 ? 0 : (int) (10000L * seekTargetPos / seekDuration));
                    curTimeView.setText(UiUtils.formatTime(seekTargetPos));
                    return true;
                }
                float change = totalY / Math.max(1, stage.getHeight()) * 1.4f;
                if (gestureMode == GESTURE_BRIGHTNESS) {
                    WindowManager.LayoutParams params = getWindow().getAttributes();
                    params.screenBrightness = Math.min(1f, Math.max(0.03f, startBrightness + change));
                    getWindow().setAttributes(params);
                    int pct = Math.round(params.screenBrightness * 100);
                    showHudProgress("亮度  " + pct + "%", pct);
                } else if (gestureMode == GESTURE_VOLUME) {
                    AudioManager am = audioFocus.manager();
                    int stream = AudioManager.STREAM_MUSIC;
                    int max = Math.max(1, am.getStreamMaxVolume(stream));
                    int level = Math.min(max, Math.max(0, startVolume + Math.round(change * max)));
                    am.setStreamVolume(stream, level, 0);
                    int pct = Math.round(level * 100f / max);
                    showHudProgress("音量  " + pct + "%", pct);
                }
                return true;
            }

            @Override
            public boolean onSingleTapConfirmed(MotionEvent e) {
                if (activeDrawer != DRAWER_NONE) {
                    closeDrawer();
                    return true;
                }
                if (locked) {
                    flashLockButton();
                    return true;
                }
                setChrome(!chromeVisible);
                return true;
            }

            @Override
            public boolean onDoubleTap(MotionEvent e) {
                if (locked || activeDrawer != DRAWER_NONE) return false;
                float ratio = e.getX() / Math.max(1f, stage.getWidth());
                if (ratio < 0.35f) {
                    jump(-10000);
                    showTempHud("«  快退 10 秒", null, 800);
                } else if (ratio > 0.65f) {
                    jump(10000);
                    showTempHud("快进 10 秒  »", null, 800);
                } else {
                    boolean wasPlaying = player != null && player.isPlaying();
                    togglePlayPause();
                    showTempHud(wasPlaying ? "已暂停" : "继续播放", null, 700);
                }
                return true;
            }

            @Override
            public void onLongPress(MotionEvent e) {
                if (locked || activeDrawer != DRAWER_NONE) return;
                if (player != null && player.isPlaying()) {
                    holding = true;
                    float boost = Math.min(4f, Math.max(2f, speed * 1.5f));
                    player.setRate(boost);
                    speedBanner.setText("▶▶  " + UiUtils.formatSpeed(boost) + " 倍速播放中 · 松手恢复");
                    speedBanner.setVisibility(View.VISIBLE);
                    speedBanner.setAlpha(0f);
                    speedBanner.animate().alpha(1f).setDuration(140).start();
                }
            }
        });

        ScaleGestureDetector pinch = new ScaleGestureDetector(this, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override
            public boolean onScaleBegin(ScaleGestureDetector detector) {
                pinching = true;
                return !locked && activeDrawer == DRAWER_NONE;
            }

            @Override
            public boolean onScale(ScaleGestureDetector g) {
                if (locked || activeDrawer != DRAWER_NONE) return false;
                zoom = Math.max(0.8f, Math.min(3f, zoom * g.getScaleFactor()));
                resize();
                showTempHud("缩放  " + Math.round(zoom * 100) + "%", null, 700);
                updateSubtitle();
                return true;
            }

            @Override
            public void onScaleEnd(ScaleGestureDetector detector) {
                pinching = false;
            }
        });

        gestureLayer.setOnTouchListener((v, e) -> {
            boolean wasPinching = pinching;
            if (!locked) pinch.onTouchEvent(e);
            if (pinch.isInProgress()) {
                if (!wasPinching) {
                    MotionEvent cancel = MotionEvent.obtain(e);
                    cancel.setAction(MotionEvent.ACTION_CANCEL);
                    gestures.onTouchEvent(cancel);
                    cancel.recycle();
                }
            } else {
                gestures.onTouchEvent(e);
            }
            int action = e.getActionMasked();
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL || e.getPointerCount() > 1) {
                releaseHold();
            }
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                if (gestureMode == GESTURE_SEEK) {
                    if (player != null && player.isSeekable()) {
                        player.setTime(seekTargetPos);
                        notifySubSeek(seekTargetPos);
                    }
                    dragging = false;
                    hideHud();
                    if (chromeVisible) {
                        ui.removeCallbacks(hideChrome);
                        ui.postDelayed(hideChrome, 4000);
                    }
                } else if (gestureMode == GESTURE_BRIGHTNESS || gestureMode == GESTURE_VOLUME) {
                    hideHud();
                }
                gestureMode = GESTURE_NONE;
                pinching = false;
            }
            return true;
        });
    }

    private void open(long position) {
        release();
        if (engine == null) return;
        if (nextEpisodePrompt != null) nextEpisodePrompt.setVisibility(View.GONE);
        showLoading("正在读取电脑上的视频…");
        try {
            String cookie = getIntent().getStringExtra("cookie");
            if (cookie == null || cookie.isEmpty()) throw new IllegalStateException("请返回并重新配对");
            file = new LibraryFile(new URL(currentUrl), cookie);
            HandlerThread worker = new HandlerThread("XueJi media reader");
            worker.start();
            try {
                descriptor = getSystemService(StorageManager.class).openProxyFileDescriptor(
                        ParcelFileDescriptor.MODE_READ_ONLY, file, new Handler(worker.getLooper()));
            } catch (Exception e) {
                worker.quitSafely();
                throw e;
            }
            restore = Math.max(0, position);
            ended = false;
            player = new MediaPlayer(engine);
            player.getVLCVout().setVideoView(picture);
            player.getVLCVout().attachViews((out, w, h, vw, vh, sn, sd) -> {
                if (vw > 0 && vh > 0) {
                    aspect = vw * (sn > 0 && sd > 0 ? (double) sn / sd : 1.0) / vh;
                    resize();
                }
            });
            Media media = new Media(engine, descriptor.getFileDescriptor());
            media.setHWDecoderEnabled(hardware, false);
            player.setMedia(media);
            media.release();
            final MediaPlayer boundPlayer = player;
            final LibraryFile boundFile = file;
            player.setEventListener(e -> {
                if (player != boundPlayer) return;
                switch (e.type) {
                    case MediaPlayer.Event.Buffering:
                        if (loading && e.getBuffering() < 99f) {
                            hudTitle.setText("正在缓冲  " + Math.round(e.getBuffering()) + "%");
                        }
                        break;
                    case MediaPlayer.Event.Playing:
                        if (!foreground && !inPip) {
                            player.pause();
                            break;
                        }
                        setKeepScreenOn(true);
                        setNoisyReceiver(true);
                        audioFocus.request();
                        if (!holding) player.setRate(speed);
                        if (nextEpisodePrompt != null) nextEpisodePrompt.setVisibility(View.GONE);
                        updateSeekMarkers();
                        updateSeekLoop();
                        hideHud();
                        if (!inPip) setChrome(true);
                        break;
                    case MediaPlayer.Event.Paused:
                        setKeepScreenOn(false);
                        setNoisyReceiver(false);
                        audioFocus.abandon();
                        if (!inPip) setChrome(true);
                        savePosition();
                        break;
                    case MediaPlayer.Event.SeekableChanged:
                    case MediaPlayer.Event.LengthChanged:
                        updateSeekMarkers();
                        updateSeekLoop();
                        if (restore > 0 && player.getLength() > 0 && player.isSeekable()) {
                            player.setTime(restore);
                            restore = 0;
                        }
                        break;
                    case MediaPlayer.Event.EndReached:
                        ended = true;
                        setKeepScreenOn(false);
                        setNoisyReceiver(false);
                        audioFocus.abandon();
                        saveCompletedPosition();
                        hideHud();
                        boolean hasNext = currentPlaylistIndex() >= 0 && currentPlaylistIndex() + 1 < playlist.length();
                        if (nextEpisodePrompt != null && !inPip) {
                            nextEpisodePrompt.setVisibility(hasNext ? View.VISIBLE : View.GONE);
                        }
                        if (!inPip) setChrome(true);
                        break;
                    case MediaPlayer.Event.EncounteredError:
                        ended = true;
                        setKeepScreenOn(false);
                        setNoisyReceiver(false);
                        audioFocus.abandon();
                        showHudText(boundFile.problem != null ? boundFile.problem : "视频打开失败", "可在右上角「⋯」切换软/硬解后重试");
                        if (!inPip) setChrome(true);
                        break;
                }
            });
            player.play();
            ui.removeCallbacks(tick);
            if (foreground) ui.post(tick);
        } catch (Exception e) {
            release();
            showHudText("无法打开视频", e.getMessage());
        }
    }

    /** Keep TextureView at base screen dimensions and apply pinch zoom via View transform (no GPU texture OOM). */
    private void resize() {
        if (stage == null || picture == null) return;
        int sw = stage.getWidth(), sh = stage.getHeight();
        if (sw <= 0 || sh <= 0) return;
        int w, h;
        if (scaleMode == SCALE_STRETCH) {
            w = sw;
            h = sh;
        } else if (scaleMode == SCALE_FILL) {
            double baseW = Math.max(sw, sh * aspect);
            w = (int) Math.round(baseW);
            h = (int) Math.round(w / aspect);
        } else {
            double baseW = Math.min(sw, sh * aspect);
            w = (int) Math.round(baseW);
            h = (int) Math.round(w / aspect);
        }
        w = Math.max(1, w);
        h = Math.max(1, h);
        FrameLayout.LayoutParams params = (FrameLayout.LayoutParams) picture.getLayoutParams();
        if (params.width != w || params.height != h) {
            params.width = w;
            params.height = h;
            picture.setLayoutParams(params);
        }
        picture.setScaleX(zoom);
        picture.setScaleY(zoom);
        if (player != null) {
            player.setAspectRatio(scaleMode == SCALE_STRETCH ? (sw + ":" + sh) : null);
            player.getVLCVout().setWindowSize(w, h);
        }
    }

    private void jump(long delta) {
        if (player != null && player.isSeekable() && player.getLength() > 0) {
            long target = Math.max(0, Math.min(player.getLength(), player.getTime() + delta));
            player.setTime(target);
            notifySubSeek(target);
        }
    }

    private void playNext() {
        int idx = currentPlaylistIndex();
        if (idx >= 0 && idx + 1 < playlist.length()) switchTo(idx + 1);
        else notice("已是最后一个视频");
    }

    private void switchTo(int index) {
        JSONObject next = playlist.optJSONObject(index);
        if (next == null || next.optLong("id") == id) return;
        savePosition(true, false);
        clearLoop();
        resetAiSubtitles(true);
        lastSavedPosMs = -1;
        videoGeneration++;
        info = null;
        id = next.optLong("id");
        titleView.setText(next.optString("name"));
        updateHeartStyle(0);
        updateMilkStyle(0, 0);
        markerBtn.setText("标记");
        if (seek != null) seek.setMarkerFractions(null);
        currentUrl = currentUrl.substring(0, currentUrl.lastIndexOf('/') + 1) + id;
        getIntent().putExtra("url", currentUrl);
        updatePlaylistUi();
        open(0);
        loadInfo(0);
        setChrome(true);
    }

    private void promptNotesAndState() {
        if (info == null) return;
        if (activeDialog != null && activeDialog.isShowing()) {
            activeDialog.dismiss();
        }
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setPadding(dp(20), dp(12), dp(20), dp(4));

        TextView stateLabel = new TextView(this);
        stateLabel.setText("学习状态");
        stateLabel.setTextColor(TEXT_MUTED);
        stateLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        wrap.addView(stateLabel);

        Spinner stateSpinner = new Spinner(this);
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, LEARNING_STATES);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        stateSpinner.setAdapter(adapter);
        String curState = info.optString("state", "未学");
        for (int i = 0; i < LEARNING_STATES.length; i++) {
            if (LEARNING_STATES[i].equals(curState)) {
                stateSpinner.setSelection(i);
                break;
            }
        }
        LinearLayout.LayoutParams spLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        spLp.topMargin = dp(4);
        spLp.bottomMargin = dp(10);
        wrap.addView(stateSpinner, spLp);

        TextView notesLabel = new TextView(this);
        notesLabel.setText("学习笔记");
        notesLabel.setTextColor(TEXT_MUTED);
        notesLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        wrap.addView(notesLabel);

        EditText notesInput = new EditText(this);
        notesInput.setHint("记录要点或心得…");
        notesInput.setText(info.optString("notes", ""));
        notesInput.setTextColor(Color.WHITE);
        notesInput.setHintTextColor(0x88FFFFFF);
        notesInput.setMinLines(3);
        notesInput.setMaxLines(6);
        notesInput.setGravity(Gravity.TOP | Gravity.START);
        wrap.addView(notesInput);

        final JSONArray keepTags = info.optJSONArray("tags") != null ? info.optJSONArray("tags") : new JSONArray();
        activeDialog = new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("编辑笔记与学习状态")
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("保存", (d, i) -> {
                    String nextState = LEARNING_STATES[Math.max(0, Math.min(LEARNING_STATES.length - 1, stateSpinner.getSelectedItemPosition()))];
                    String nextNotes = notesInput.getText().toString();
                    sync("edit", v -> {
                        updateInfo(v);
                        showTempHud("已保存笔记与状态", nextState, 1000);
                    }, "tags", keepTags, "notes", nextNotes, "state", nextState);
                })
                .create();
        activeDialog.setOnDismissListener(d -> {
            if (activeDialog == d) activeDialog = null;
            applySystemBars();
        });
        activeDialog.show();
    }

    private void promptMilk() {
        if (info == null) {
            notice("视频信息加载中…");
            return;
        }
        final long posMs = player == null ? 0L : Math.max(0L, player.getTime());
        final double posSec = posMs / 1000.0;
        JSONObject milk = info.optJSONObject("milk");
        long yearCount = milk == null ? 0 : milk.optLong("year");
        long totalCount = milk == null ? 0 : milk.optLong("total");

        if (activeDialog != null && activeDialog.isShowing()) {
            activeDialog.dismiss();
        }
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setPadding(dp(20), dp(12), dp(20), dp(4));

        TextView meta = new TextView(this);
        meta.setText("当前位置：" + UiUtils.formatTime(posMs) + "\n本视频统计：本年 " + yearCount + " 杯 · 累计 " + totalCount + " 杯");
        meta.setTextColor(TEXT_MUTED);
        meta.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        meta.setPadding(0, 0, 0, dp(8));
        wrap.addView(meta);

        EditText dateInput = new EditText(this);
        dateInput.setHint("记录时间（留空为当前，格式 YYYY-MM-DD HH:MM）");
        dateInput.setSingleLine(true);
        dateInput.setTextColor(Color.WHITE);
        dateInput.setHintTextColor(0x88FFFFFF);
        dateInput.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f);

        LinearLayout chipRow = new LinearLayout(this);
        chipRow.setOrientation(LinearLayout.HORIZONTAL);
        TextView nowChip = createPillButton("现在", v -> dateInput.setText(""));
        TextView yestChip = createPillButton("昨天此时", v -> {
            Calendar cal = Calendar.getInstance();
            cal.add(Calendar.DAY_OF_YEAR, -1);
            dateInput.setText(milkDateFmt.format(cal.getTime()));
        });
        TextView twoDaysChip = createPillButton("前天此时", v -> {
            Calendar cal = Calendar.getInstance();
            cal.add(Calendar.DAY_OF_YEAR, -2);
            dateInput.setText(milkDateFmt.format(cal.getTime()));
        });
        LinearLayout.LayoutParams cLp2 = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cLp2.leftMargin = dp(6);
        LinearLayout.LayoutParams cLp3 = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cLp3.leftMargin = dp(6);
        chipRow.addView(nowChip);
        chipRow.addView(yestChip, cLp2);
        chipRow.addView(twoDaysChip, cLp3);
        LinearLayout.LayoutParams chipWrapLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        chipWrapLp.bottomMargin = dp(6);
        wrap.addView(chipRow, chipWrapLp);
        wrap.addView(dateInput);

        EditText input = new EditText(this);
        input.setHint("备注（可选）");
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0x88FFFFFF);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(500)});
        wrap.addView(input);

        activeDialog = new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("🥛 记录一杯牛奶")
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("确认记录", (d, i) -> {
                    String note = input.getText().toString().trim();
                    String rec = dateInput.getText().toString().trim();
                    if (!rec.isEmpty()) {
                        sync("milk", v -> {
                            updateInfo(v);
                            JSONObject m = info == null ? null : info.optJSONObject("milk");
                            long y = m == null ? 1 : m.optLong("year", 1);
                            showTempHud("🥛 已补录一杯牛奶", "本视频今年第 " + y + " 杯 · " + rec, 1400);
                        }, "position", posSec, "note", note, "recorded_at", rec);
                    } else {
                        sync("milk", v -> {
                            updateInfo(v);
                            JSONObject m = info == null ? null : info.optJSONObject("milk");
                            long y = m == null ? 1 : m.optLong("year", 1);
                            showTempHud("🥛 已记录一杯牛奶", "本视频今年第 " + y + " 杯 · " + UiUtils.formatTime(posMs), 1400);
                        }, "position", posSec, "note", note);
                    }
                })
                .create();
        activeDialog.setOnDismissListener(d -> {
            if (activeDialog == d) activeDialog = null;
            applySystemBars();
        });
        activeDialog.show();
    }

    private void editValue(String name, String old, Consumer<String> commit) {
        if (activeDialog != null && activeDialog.isShowing()) {
            activeDialog.dismiss();
        }
        EditText input = new EditText(this);
        input.setText(old);
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0x88FFFFFF);
        input.selectAll();
        FrameLayout wrap = new FrameLayout(this);
        wrap.setPadding(dp(20), dp(12), dp(20), dp(4));
        wrap.addView(input);
        activeDialog = new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle(name)
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("保存", (d, i) -> commit.accept(input.getText().toString().trim()))
                .create();
        activeDialog.setOnDismissListener(d -> {
            if (activeDialog == d) activeDialog = null;
            applySystemBars();
        });
        activeDialog.show();
    }

    private void saveCover() {
        if (player == null || info == null || !picture.isAvailable()) {
            notice("尚无可用画面");
            return;
        }
        if (player.isPlaying()) player.pause();
        final JSONArray stamp = info.optJSONArray("stamp");
        final double curAspect = aspect;
        final Bitmap frame = picture.getBitmap(256, Math.max(1, Math.min(512, (int) (256 / curAspect))));
        if (frame == null) {
            notice("无法读取当前画面");
            return;
        }
        bgExecutor.execute(() -> {
            Bitmap cover = null;
            try {
                cover = Bitmap.createBitmap(256, 144, Bitmap.Config.ARGB_8888);
                Canvas c = new Canvas(cover);
                c.drawColor(Color.BLACK);
                float w = Math.min(256, 144 * (float) curAspect);
                float h = (float) (w / curAspect);
                c.drawBitmap(frame, null, new RectF((256 - w) / 2, (144 - h) / 2, (256 + w) / 2, (144 + h) / 2), new Paint(Paint.FILTER_BITMAP_FLAG));
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                cover.compress(Bitmap.CompressFormat.PNG, 100, out);
                String encoded = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
                ui.post(() -> {
                    if (!isDestroyed()) {
                        sync("cover", v -> {
                            updateInfo(v);
                            notice("封面已同步到电脑");
                        }, "stamp", stamp, "png", encoded);
                    }
                });
            } finally {
                frame.recycle();
                if (cover != null) cover.recycle();
            }
        });
    }

    private void releaseHold() {
        if (holding) {
            holding = false;
            if (player != null) player.setRate(speed);
            speedBanner.animate().cancel();
            speedBanner.setVisibility(View.GONE);
        }
    }

    /** Cancel active HTTP stream immediately and tear down LibVLC off the UI thread to prevent ANR. */
    private void release() {
        ui.removeCallbacks(tick);
        releaseHold();
        setKeepScreenOn(false);
        setNoisyReceiver(false);
        audioFocus.abandon();

        final MediaPlayer oldPlayer = player;
        final LibraryFile oldFile = file;
        final ParcelFileDescriptor oldDescriptor = descriptor;
        player = null;
        file = null;
        descriptor = null;

        if (oldFile != null) {
            oldFile.cancel();
        }
        if (oldPlayer != null) {
            oldPlayer.setEventListener(null);
            try {
                oldPlayer.getVLCVout().detachViews();
            } catch (Exception ignored) {
            }
        }
        if (oldPlayer != null || oldDescriptor != null) {
            mediaExecutor.execute(() -> {
                if (oldPlayer != null) {
                    try { oldPlayer.stop(); } catch (Exception ignored) {}
                    try { oldPlayer.release(); } catch (Exception ignored) {}
                }
                if (oldDescriptor != null) {
                    try { oldDescriptor.close(); } catch (IOException ignored) {}
                }
            });
        }
    }

    private void enterPipIfPlaying(boolean userRequested) {
        if (Build.VERSION.SDK_INT < 26 || isFinishing() || isDestroyed()) return;
        if (player == null || (!userRequested && !player.isPlaying())) return;
        try {
            double clamped = Math.max(0.42, Math.min(2.39, aspect > 0 ? aspect : (16.0 / 9.0)));
            int rw = (int) Math.round(clamped * 1000.0);
            PictureInPictureParams params = new PictureInPictureParams.Builder()
                    .setAspectRatio(new Rational(Math.max(420, rw), 1000))
                    .build();
            enterPictureInPictureMode(params);
        } catch (Throwable ignored) {
            if (userRequested) notice("当前设备或状态不支持画中画");
        }
    }

    @Override
    protected void onUserLeaveHint() {
        super.onUserLeaveHint();
        if (player != null && player.isPlaying()) {
            enterPipIfPlaying(false);
        }
    }

    @Override
    public void onPictureInPictureModeChanged(boolean isInPictureInPictureMode, Configuration newConfig) {
        super.onPictureInPictureModeChanged(isInPictureInPictureMode, newConfig);
        inPip = isInPictureInPictureMode;
        if (inPip) {
            closeDrawer();
            topBar.setVisibility(View.GONE);
            bottomBar.setVisibility(View.GONE);
            centerControls.setVisibility(View.GONE);
            lockBtn.setVisibility(View.GONE);
            hudBox.setVisibility(View.GONE);
            speedBanner.setVisibility(View.GONE);
            if (nextEpisodePrompt != null) nextEpisodePrompt.setVisibility(View.GONE);
        } else {
            applySystemBars();
            setChrome(true);
            stage.post(this::resize);
        }
        updateSubOverlayLayout();
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        updateOrientationUi();
        if (!inPip) applySystemBars();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus && !inPip) applySystemBars();
    }

    @Override
    public void onBackPressed() {
        if (activeDrawer != DRAWER_NONE) closeDrawer();
        else if (locked) flashLockButton();
        else if (isLandscape() && enteredLandscape) toggleFullscreen();
        else super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        foreground = true;
        inPip = Build.VERSION.SDK_INT >= 24 && isInPictureInPictureMode();
        if (!inPip) applySystemBars();
        if (player != null) {
            ui.removeCallbacks(tick);
            ui.post(tick);
        }
        scheduleSubPoll();
    }

    @Override
    protected void onPause() {
        boolean pipActive = Build.VERSION.SDK_INT >= 24 && isInPictureInPictureMode();
        inPip = pipActive;
        foreground = false;
        releaseHold();
        savePosition(true, true);
        if (!pipActive) {
            ui.removeCallbacks(tick);
            ui.removeCallbacks(subPollRunnable);
            setKeepScreenOn(false);
            if (player != null && player.isPlaying()) {
                player.pause();
            }
        }
        super.onPause();
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (inPip || !foreground) {
            savePosition(true, true);
            ui.removeCallbacks(tick);
            ui.removeCallbacks(subPollRunnable);
            setKeepScreenOn(false);
            setNoisyReceiver(false);
            if (player != null && player.isPlaying()) {
                player.pause();
            }
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle b) {
        super.onSaveInstanceState(b);
        if (currentUrl != null) b.putString("url", currentUrl);
        if (player != null) b.putLong("position", Math.max(0, player.getTime()));
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacks(hideChrome);
        ui.removeCallbacks(hideLockOnly);
        ui.removeCallbacks(hideHudTask);
        ui.removeCallbacks(unlockOrientationTask);
        resetAiSubtitles(true);
        if (activeDialog != null && activeDialog.isShowing()) {
            activeDialog.dismiss();
            activeDialog = null;
        }
        savePosition(true, true);
        release();
        final LibVLC oldEngine = engine;
        engine = null;
        if (oldEngine != null) {
            mediaExecutor.execute(() -> {
                try { oldEngine.release(); } catch (Exception ignored) {}
            });
        }
        mediaExecutor.shutdown();
        bgExecutor.shutdown();
        if (api != null) {
            api.close();
            api = null;
        }
        super.onDestroy();
    }
}
