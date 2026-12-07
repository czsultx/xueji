package cn.xueji.mobile;

import android.animation.Animator;
import android.animation.AnimatorListenerAdapter;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.ClipDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.graphics.drawable.RippleDrawable;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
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
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.DisplayCutout;
import android.view.GestureDetector;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.TextureView;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.videolan.libvlc.LibVLC;
import org.videolan.libvlc.Media;
import org.videolan.libvlc.MediaPlayer;

import java.io.ByteArrayOutputStream;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Date;
import java.util.Locale;
import java.util.function.Consumer;

public class Player extends Activity {
    private static final int ACCENT = 0xFF5CE1C6;
    private static final int CORAL = 0xFFFF6B81;
    private static final int SURFACE_GLASS = 0x9E0D171B;
    private static final int SURFACE_BORDER = 0x2AFFFFFF;
    private static final int DRAWER_BG = 0xF20B1317;
    private static final int TEXT_MUTED = 0xB8E6F2EF;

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

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final SimpleDateFormat clockFmt = new SimpleDateFormat("HH:mm", Locale.ROOT);

    private LibVLC engine;
    private MediaPlayer player;
    private ParcelFileDescriptor descriptor;
    private LibraryFile file;
    private LibraryApi api;
    private AudioManager audio;
    private AudioFocusRequest audioFocusRequest;
    private boolean hasAudioFocus;

    private FrameLayout stage;
    private TextureView picture;
    private View gestureLayer;

    private LinearLayout topBar;
    private TextView titleView;
    private TextView subtitleView;
    private TextView heartBtn;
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

    private JSONObject info;
    private JSONArray playlist = new JSONArray();

    private boolean dragging, holding, hardware, ended, foreground, loading;
    private boolean chromeVisible = true, locked, enteredLandscape;
    private int scaleMode = SCALE_FIT;
    private int activeDrawer = DRAWER_NONE;
    private int gestureMode = GESTURE_NONE;
    private int insetL, insetT, insetR, insetB;

    private float speed = 1f, zoom = 1f;
    private double aspect = 16.0 / 9.0;
    private long restore, id, lastSave, videoGeneration;

    private float startBrightness;
    private int startVolume;
    private long seekStartPos, seekTargetPos, seekDuration;

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private float dpf(float n) {
        return n * getResources().getDisplayMetrics().density;
    }

    private boolean isLandscape() {
        return getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
    }

    private void notice(String text) {
        if (!isDestroyed() && !isFinishing() && text != null && !text.isEmpty()) {
            Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
        }
    }

    private static String time(long ms) {
        long s = Math.max(0, ms) / 1000;
        return s >= 3600
                ? String.format(Locale.ROOT, "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60)
                : String.format(Locale.ROOT, "%02d:%02d", s / 60, s % 60);
    }

    private static String formatSpeed(float r) {
        if (Math.abs(r - Math.round(r)) < 0.01f) {
            return Math.round(r) + ".0×";
        }
        String s = String.format(Locale.ROOT, "%.2f", r).replaceAll("0+$", "");
        return s + "×";
    }

    private Drawable withRipple(Drawable bg) {
        return new RippleDrawable(ColorStateList.valueOf(0x38FFFFFF), bg, null);
    }

    private GradientDrawable roundRect(int fillColor, int radiusDp, int strokeColor) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fillColor);
        d.setCornerRadius(dpf(radiusDp));
        if (strokeColor != 0) {
            d.setStroke(Math.max(1, dp(1)), strokeColor);
        }
        return d;
    }

    private GradientDrawable circleBg(int fillColor, int strokeColor) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(fillColor);
        if (strokeColor != 0) {
            d.setStroke(Math.max(1, dp(1)), strokeColor);
        }
        return d;
    }

    private void requestAudioFocus() {
        try {
            if (audio == null || hasAudioFocus) return;
            if (audioFocusRequest == null) {
                AudioAttributes attrs = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                        .build();
                audioFocusRequest = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                        .setAudioAttributes(attrs)
                        .setOnAudioFocusChangeListener(change -> {
                            if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
                                if (player != null && player.isPlaying()) player.pause();
                            }
                        })
                        .build();
            }
            hasAudioFocus = audio.requestAudioFocus(audioFocusRequest) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
        } catch (Throwable ignored) {
        }
    }

    private void abandonAudioFocus() {
        try {
            if (audio != null && audioFocusRequest != null && hasAudioFocus) {
                audio.abandonAudioFocusRequest(audioFocusRequest);
                hasAudioFocus = false;
            }
        } catch (Throwable ignored) {
        }
    }

    private void applySystemBars() {
        try {
            Window w = getWindow();
            if (w == null) return;
            if (Build.VERSION.SDK_INT >= 28) {
                WindowManager.LayoutParams lp = w.getAttributes();
                lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
                w.setAttributes(lp);
            }
            if (w.peekDecorView() == null) return;
            if (Build.VERSION.SDK_INT >= 30) {
                w.setDecorFitsSystemWindows(false);
                WindowInsetsController ctrl = w.getInsetsController();
                if (ctrl != null) {
                    ctrl.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                    ctrl.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                }
            } else {
                w.getDecorView().setSystemUiVisibility(
                        View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
            }
        } catch (Throwable ignored) {
        }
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
        info = (JSONObject) value;
        titleView.setText(info.optString("name"));
        long fav = info.optLong("favorite");
        updateHeartStyle(fav);
        JSONArray markers = info.optJSONArray("markers");
        int mCount = markers == null ? 0 : markers.length();
        markerBtn.setText(mCount > 0 ? "标记 " + mCount : "标记");
        updateSeekMarkers();
        updateSubtitle();
        if (activeDrawer == DRAWER_MARKERS) {
            populateMarkersDrawer();
        }
    }

    private void updateHeartStyle(long fav) {
        boolean land = isLandscape();
        heartBtn.setText(fav > 0 ? "♥ " + fav : (land ? "♡ 喜欢" : "♡"));
        heartBtn.setTextColor(fav > 0 ? CORAL : Color.WHITE);
        heartBtn.setBackground(withRipple(roundRect(fav > 0 ? 0x44FF6B81 : SURFACE_GLASS, 18, fav > 0 ? 0x88FF6B81 : SURFACE_BORDER)));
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
            sb.append("  ·  ").append(formatSpeed(speed));
        }
        if (zoom > 1.02f || zoom < 0.98f) {
            sb.append("  ·  ").append(Math.round(zoom * 100)).append("%");
        }
        sb.append("  ·  ").append(clockFmt.format(new Date()));
        subtitleView.setText(sb.toString());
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
        if (info == null || player == null || restore > 0 || player.getLength() <= 0 || player.getTime() < 0) return;
        sync("progress", null,
                "stamp", info.optJSONArray("stamp"),
                "position", player.getTime() / 1000.0,
                "duration", player.getLength() / 1000.0);
        lastSave = SystemClock.elapsedRealtime();
    }

    private void loadInfo(long position) {
        sync("open", v -> {
            updateInfo(v);
            JSONObject progress = info.optJSONObject("progress");
            if (position == 0 && progress != null) {
                double seconds = progress.optDouble("position", 0);
                if (seconds > 0 && seconds < progress.optDouble("duration", 0) - 2) {
                    restore = (long) (seconds * 1000);
                    if (player != null && player.isSeekable()) {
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
        if (locked) {
            fadeView(lockBtn, false);
        }
    };

    private final Runnable hideHudTask = this::hideHud;

    private void fadeView(View v, boolean show) {
        v.animate().cancel();
        if (show) {
            if (v.getVisibility() != View.VISIBLE) {
                v.setAlpha(0f);
                v.setVisibility(View.VISIBLE);
            }
            v.animate().alpha(1f).setDuration(180).setListener(null).start();
        } else {
            if (v.getVisibility() == View.VISIBLE) {
                v.animate().alpha(0f).setDuration(180).setListener(new AnimatorListenerAdapter() {
                    @Override
                    public void onAnimationEnd(Animator animation) {
                        v.setVisibility(View.GONE);
                    }
                }).start();
            }
        }
    }

    private void setChrome(boolean visible) {
        if (locked) {
            visible = false;
        }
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

    private void showLoading(String message) {
        loading = true;
        ui.removeCallbacks(hideHudTask);
        hudSpinner.setVisibility(View.VISIBLE);
        hudBar.setVisibility(View.GONE);
        hudTitle.setText(message);
        hudSub.setVisibility(View.GONE);
        hudBox.setVisibility(View.VISIBLE);
        hudBox.setAlpha(1f);
        if (chromeVisible) {
            centerControls.setVisibility(View.GONE);
        }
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
        centerControls.setVisibility(View.GONE);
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
        centerControls.setVisibility(View.GONE);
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
            centerControls.setVisibility(View.VISIBLE);
            centerControls.setAlpha(1f);
        }
    }

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            if (player == null) return;
            long duration = Math.max(0, player.getLength());
            long pos = Math.max(0, player.getTime());
            if (!dragging) {
                seek.setProgress(duration == 0 ? 0 : (int) (10000L * pos / duration));
                curTimeView.setText(time(pos));
                totalTimeView.setText(time(duration));
            }
            seek.setEnabled(duration > 0 && player.isSeekable());
            if (player.isPlaying() && SystemClock.elapsedRealtime() - lastSave > 15000) {
                savePosition();
            }
            int playKind = ended ? IconView.REPLAY : player.isPlaying() ? IconView.PAUSE : IconView.PLAY;
            centerPlayIcon.setKind(playKind);
            miniPlayIcon.setKind(playKind);
            if (chromeVisible) {
                updateSubtitle();
            }
            ui.postDelayed(this, 350);
        }
    };

    private void togglePlayPause() {
        if (player == null || ended) {
            open(0);
            return;
        }
        if (player.isPlaying()) {
            player.pause();
        } else {
            player.play();
        }
        setChrome(true);
    }

    private void toggleFullscreen() {
        if (isLandscape()) {
            enteredLandscape = false;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT);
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
        if (activeDrawer == DRAWER_MORE) {
            populateMoreDrawer();
        }
    }

    private void updateOrientationUi() {
        boolean land = isLandscape();
        fullscreenIcon.setKind(land ? IconView.EXIT_FULLSCREEN : IconView.FULLSCREEN);
        fullscreenBtn.setContentDescription(land ? "退出全屏" : "横屏全屏");
        backIcon.setContentDescription(land && enteredLandscape ? "退出横屏全屏" : "返回资料库");
        updateHeartStyle(info == null ? 0 : info.optLong("favorite"));
        applySafeInsets();
        if (activeDrawer != DRAWER_NONE) {
            layoutDrawerPanel();
        }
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
        FrameLayout.LayoutParams ilp = new FrameLayout.LayoutParams(dp(iconSizeDp), dp(iconSizeDp), Gravity.CENTER);
        box.addView(icon, ilp);
        box.setOnClickListener(v -> onClick.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(sizeDp), dp(sizeDp));
        box.setLayoutParams(lp);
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
        outer.setColor(0x555CE1C6);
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
        audio = (AudioManager) getSystemService(AUDIO_SERVICE);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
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
            if ((r - l) != (or - ol) || (b - t) != (ob - ot)) {
                resize();
            }
        });

        gestureLayer = new View(this);
        stage.addView(gestureLayer, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        buildTopBar();
        buildCenterControls();
        buildLockButton();
        buildHudAndBanner();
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

        try {
            engine = new LibVLC(this);
            String url = getIntent().getStringExtra("url");
            id = Long.parseLong(Uri.parse(url).getLastPathSegment());
            try {
                api = new LibraryApi(url, getIntent().getStringExtra("cookie"));
                String filter = getIntent().getStringExtra("queue");
                if (filter != null) {
                    JSONObject q = new JSONObject(filter);
                    q.put("op", "queue");
                    api.send(q, v -> {
                        playlist = (JSONArray) v;
                        updatePlaylistUi();
                    }, this::notice);
                }
            } catch (Exception e) {
                notice("资料库连接失败");
            }
            long pos = state == null ? 0 : state.getLong("position");
            open(pos);
            loadInfo(pos);
            setChrome(true);
        } catch (RuntimeException | LinkageError e) {
            showHudText("解码引擎无法启动", e.getClass().getSimpleName());
        }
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
        FrameLayout backWrap = createIconCircle(backIcon, 40, 22, SURFACE_GLASS, SURFACE_BORDER, () -> {
            if (isLandscape() && enteredLandscape) {
                toggleFullscreen();
            } else {
                finish();
            }
        });
        topBar.addView(backWrap);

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

        scaleBtn = createPillButton(SCALE_NAMES[scaleMode], v -> {
            cycleScaleMode();
            setChrome(true);
        });
        LinearLayout.LayoutParams scaleLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        scaleLp.leftMargin = dp(8);
        topBar.addView(scaleBtn, scaleLp);

        IconView moreIcon = new IconView(this, IconView.MORE, Color.WHITE);
        FrameLayout moreWrap = createIconCircle(moreIcon, 38, 20, SURFACE_GLASS, SURFACE_BORDER, () -> openDrawer(DRAWER_MORE));
        LinearLayout.LayoutParams moreLp = (LinearLayout.LayoutParams) moreWrap.getLayoutParams();
        moreLp.leftMargin = dp(8);
        topBar.addView(moreWrap, moreLp);

        stage.addView(topBar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP));
    }

    private void buildCenterControls() {
        centerControls = new LinearLayout(this);
        centerControls.setOrientation(LinearLayout.HORIZONTAL);
        centerControls.setGravity(Gravity.CENTER);

        IconView rewIcon = new IconView(this, IconView.REW10, Color.WHITE);
        FrameLayout rewBtn = createIconCircle(rewIcon, 48, 24, SURFACE_GLASS, SURFACE_BORDER, () -> {
            jump(-10000);
            showTempHud("«  快退 10 秒", null, 700);
            setChrome(true);
        });
        centerControls.addView(rewBtn);

        centerPlayIcon = new IconView(this, IconView.PLAY, Color.WHITE);
        FrameLayout mainPlayBtn = createIconCircle(centerPlayIcon, 66, 30, 0xBB102026, 0xCC5CE1C6, this::togglePlayPause);
        LinearLayout.LayoutParams plp = (LinearLayout.LayoutParams) mainPlayBtn.getLayoutParams();
        plp.leftMargin = dp(28);
        plp.rightMargin = dp(28);
        centerControls.addView(mainPlayBtn, plp);

        IconView fwdIcon = new IconView(this, IconView.FWD10, Color.WHITE);
        FrameLayout fwdBtn = createIconCircle(fwdIcon, 48, 24, SURFACE_GLASS, SURFACE_BORDER, () -> {
            jump(10000);
            showTempHud("快进 10 秒  »", null, 700);
            setChrome(true);
        });
        centerControls.addView(fwdBtn);

        stage.addView(centerControls, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));

        nextEpisodePrompt = new TextView(this);
        nextEpisodePrompt.setText("播放下一集  →");
        nextEpisodePrompt.setTextColor(0xFF06251F);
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

        FrameLayout.LayoutParams hudLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        stage.addView(hudBox, hudLp);

        speedBanner = new TextView(this);
        speedBanner.setText("▶▶  2.0× 倍速播放中 · 松手恢复");
        speedBanner.setTextColor(0xFF06251F);
        speedBanner.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        speedBanner.setTypeface(Typeface.DEFAULT_BOLD);
        speedBanner.setPadding(dp(16), dp(7), dp(16), dp(7));
        speedBanner.setBackground(roundRect(0xEB5CE1C6, 20, 0));
        speedBanner.setVisibility(View.GONE);
        FrameLayout.LayoutParams bLp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        bLp.topMargin = dp(66);
        stage.addView(speedBanner, bLp);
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
                    curTimeView.setText(time(target));
                    showHudText(time(target) + " / " + time(player.getLength()), null);
                }
            }

            @Override
            public void onStopTrackingTouch(SeekBar s) {
                if (player != null && player.isSeekable() && player.getLength() > 0) {
                    player.setTime(player.getLength() * s.getProgress() / 10000L);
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
        FrameLayout miniPlayBtn = createIconCircle(miniPlayIcon, 38, 19, 0x00000000, 0, this::togglePlayPause);
        actionRow.addView(miniPlayBtn);

        IconView nextIcon = new IconView(this, IconView.NEXT, Color.WHITE);
        nextBtn = createIconCircle(nextIcon, 38, 19, 0x00000000, 0, this::playNext);
        nextBtn.setVisibility(View.GONE);
        LinearLayout.LayoutParams nextLp = (LinearLayout.LayoutParams) nextBtn.getLayoutParams();
        nextLp.leftMargin = dp(4);
        actionRow.addView(nextBtn, nextLp);

        View spacer = new View(this);
        actionRow.addView(spacer, new LinearLayout.LayoutParams(0, 1, 1f));

        speedBtn = createPillButton(formatSpeed(speed), v -> openDrawer(DRAWER_SPEED));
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
        LinearLayout.LayoutParams fsLp = (LinearLayout.LayoutParams) fullscreenBtn.getLayoutParams();
        fsLp.leftMargin = dp(8);
        actionRow.addView(fullscreenBtn, fsLp);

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
        if (which == DRAWER_SPEED) {
            drawerTitleView.setText("播放速度");
            populateSpeedDrawer();
        } else if (which == DRAWER_PLAYLIST) {
            drawerTitleView.setText("播放列表");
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
        drawerScroll.scrollTo(0, 0);
    }

    private void closeDrawer() {
        if (activeDrawer == DRAWER_NONE) return;
        activeDrawer = DRAWER_NONE;
        drawerOverlay.animate().cancel();
        drawerOverlay.animate().alpha(0f).setDuration(150).setListener(new AnimatorListenerAdapter() {
            @Override
            public void onAnimationEnd(Animator animation) {
                if (activeDrawer == DRAWER_NONE) {
                    drawerOverlay.setVisibility(View.GONE);
                }
            }
        }).start();
        applySystemBars();
        if (chromeVisible) {
            ui.removeCallbacks(hideChrome);
            ui.postDelayed(hideChrome, 4000);
        }
    }

    private TextView addDrawerItem(String label, String badge, boolean active, Runnable action) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(14), dp(13), dp(14), dp(13));
        row.setBackground(withRipple(roundRect(active ? 0x335CE1C6 : 0x14FFFFFF, 12, active ? 0x885CE1C6 : 0)));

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
        return tv;
    }

    private void populateSpeedDrawer() {
        float[] rates = {0.5f, 0.75f, 1.0f, 1.25f, 1.5f, 2.0f, 2.5f, 3.0f};
        for (float r : rates) {
            boolean active = Math.abs(speed - r) < 0.01f;
            addDrawerItem(formatSpeed(r) + (Math.abs(r - 1f) < 0.01f ? "  正常速度" : ""),
                    active ? "当前" : "", active, () -> {
                        speed = r;
                        if (player != null && !holding) {
                            player.setRate(speed);
                        }
                        speedBtn.setText(formatSpeed(speed));
                        speedBtn.setTextColor(Math.abs(speed - 1f) > 0.01f ? ACCENT : Color.WHITE);
                        updateSubtitle();
                        closeDrawer();
                        showTempHud("播放速度  " + formatSpeed(speed), null, 900);
                    });
        }
    }

    private void populatePlaylistDrawer() {
        if (playlist.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("当前播放列表为空");
            empty.setTextColor(TEXT_MUTED);
            empty.setPadding(dp(8), dp(24), dp(8), dp(24));
            empty.setGravity(Gravity.CENTER);
            drawerBody.addView(empty);
            return;
        }
        int activeIdx = currentPlaylistIndex();
        for (int i = 0; i < playlist.length(); i++) {
            JSONObject entry = playlist.optJSONObject(i);
            if (entry == null) continue;
            final int index = i;
            boolean active = entry.optLong("id") == id;
            addDrawerItem((i + 1) + ".  " + entry.optString("name"),
                    active ? "播放中" : "", active, () -> {
                        closeDrawer();
                        switchTo(index);
                    });
        }
        if (activeIdx > 2) {
            final int targetY = Math.max(0, (activeIdx - 1) * dp(54));
            drawerScroll.post(() -> drawerScroll.scrollTo(0, targetY));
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
        addDrawerItem("＋  在当前时刻 (" + time(nowMs) + ") 添加标记", "打点", true, () -> {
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
            badge.setText(time(tMs));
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
                showTempHud("已跳转到  " + time(tMs), mt, 900);
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = dp(8);
            drawerBody.addView(row, lp);
        }
    }

    private void populateMoreDrawer() {
        drawerBody.removeAllViews();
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
                    sync("tags", this::updateInfo, "tags", new JSONArray(Arrays.asList(s.split("[,，、]")))));
        });
        addDrawerItem("当前画面设为封面", "", false, () -> {
            closeDrawer();
            saveCover();
        });
        addDrawerItem("视频详情与下载", "", false, () -> {
            closeDrawer();
            setResult(RESULT_OK, new Intent().putExtra("details", Uri.parse(getIntent().getStringExtra("url")).getLastPathSegment()));
            finish();
        });
        addDrawerItem("返回资料库", "", false, this::finish);
    }

    private void setupGestures() {
        GestureDetector gestures = new GestureDetector(this, new GestureDetector.SimpleOnGestureListener() {
            @Override
            public boolean onDown(MotionEvent e) {
                gestureMode = GESTURE_NONE;
                startBrightness = getWindow().getAttributes().screenBrightness;
                if (startBrightness < 0) {
                    startBrightness = Settings.System.getInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 127) / 255f;
                }
                startVolume = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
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
                    showHudText(time(seekTargetPos) + " / " + time(seekDuration), sign + time(Math.abs(diff)));
                    seek.setProgress(seekDuration == 0 ? 0 : (int) (10000L * seekTargetPos / seekDuration));
                    curTimeView.setText(time(seekTargetPos));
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
                    int stream = AudioManager.STREAM_MUSIC;
                    int max = Math.max(1, audio.getStreamMaxVolume(stream));
                    int level = Math.min(max, Math.max(0, startVolume + Math.round(change * max)));
                    audio.setStreamVolume(stream, level, 0);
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
                    player.setRate(2f);
                    speedBanner.setVisibility(View.VISIBLE);
                    speedBanner.setAlpha(0f);
                    speedBanner.animate().alpha(1f).setDuration(140).start();
                }
            }
        });

        ScaleGestureDetector pinch = new ScaleGestureDetector(this, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override
            public boolean onScale(ScaleGestureDetector g) {
                if (locked || activeDrawer != DRAWER_NONE) return false;
                zoom = Math.max(0.8f, Math.min(3f, zoom * g.getScaleFactor()));
                resize();
                showTempHud("缩放  " + Math.round(zoom * 100) + "%", null, 700);
                updateSubtitle();
                return true;
            }
        });

        gestureLayer.setOnTouchListener((v, e) -> {
            if (!locked) {
                pinch.onTouchEvent(e);
            }
            if (!pinch.isInProgress()) {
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
            file = new LibraryFile(new URL(getIntent().getStringExtra("url")), cookie);
            HandlerThread worker = new HandlerThread("XueJi media reader");
            worker.start();
            try {
                descriptor = getSystemService(StorageManager.class).openProxyFileDescriptor(
                        ParcelFileDescriptor.MODE_READ_ONLY, file, new Handler(worker.getLooper()));
            } catch (Exception e) {
                worker.quitSafely();
                throw e;
            }
            restore = position;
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
            player.setEventListener(e -> {
                if (player == null) return;
                switch (e.type) {
                    case MediaPlayer.Event.Buffering:
                        if (loading && e.getBuffering() < 99f) {
                            hudTitle.setText("正在缓冲  " + Math.round(e.getBuffering()) + "%");
                        }
                        break;
                    case MediaPlayer.Event.Playing:
                        if (!foreground) {
                            player.pause();
                            break;
                        }
                        requestAudioFocus();
                        if (!holding) player.setRate(speed);
                        if (nextEpisodePrompt != null) nextEpisodePrompt.setVisibility(View.GONE);
                        updateSeekMarkers();
                        hideHud();
                        setChrome(true);
                        break;
                    case MediaPlayer.Event.Paused:
                        abandonAudioFocus();
                        setChrome(true);
                        savePosition();
                        break;
                    case MediaPlayer.Event.SeekableChanged:
                    case MediaPlayer.Event.LengthChanged:
                        updateSeekMarkers();
                        if (restore > 0 && player.isSeekable() && player.getLength() > 0) {
                            player.setTime(restore);
                            restore = 0;
                        }
                        break;
                    case MediaPlayer.Event.EndReached:
                        ended = true;
                        abandonAudioFocus();
                        hideHud();
                        boolean hasNext = currentPlaylistIndex() >= 0 && currentPlaylistIndex() + 1 < playlist.length();
                        if (nextEpisodePrompt != null) {
                            nextEpisodePrompt.setVisibility(hasNext ? View.VISIBLE : View.GONE);
                        }
                        setChrome(true);
                        break;
                    case MediaPlayer.Event.EncounteredError:
                        ended = true;
                        showHudText(file.problem != null ? file.problem : "视频打开失败", "可在右上角「⋯」切换软/硬解后重试");
                        setChrome(true);
                        break;
                }
            });
            player.play();
            ui.post(tick);
        } catch (Exception e) {
            release();
            showHudText("无法打开视频", e.getMessage());
        }
    }

    private void resize() {
        if (stage == null || picture == null) return;
        int sw = stage.getWidth(), sh = stage.getHeight();
        if (sw <= 0 || sh <= 0) return;
        int w, h;
        if (scaleMode == SCALE_STRETCH) {
            w = Math.round(sw * zoom);
            h = Math.round(sh * zoom);
        } else if (scaleMode == SCALE_FILL) {
            double baseW = Math.max(sw, sh * aspect);
            w = (int) Math.round(baseW * zoom);
            h = (int) Math.round(w / aspect);
        } else {
            double baseW = Math.min(sw, sh * aspect);
            w = (int) Math.round(baseW * zoom);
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
        if (player != null) {
            player.setAspectRatio(scaleMode == SCALE_STRETCH ? (sw + ":" + sh) : null);
            player.getVLCVout().setWindowSize(w, h);
        }
    }

    private void jump(long delta) {
        if (player != null && player.isSeekable() && player.getLength() > 0) {
            player.setTime(Math.max(0, Math.min(player.getLength(), player.getTime() + delta)));
        }
    }

    private void playNext() {
        int idx = currentPlaylistIndex();
        if (idx >= 0 && idx + 1 < playlist.length()) {
            switchTo(idx + 1);
        } else {
            notice("已是最后一个视频");
        }
    }

    private void switchTo(int index) {
        JSONObject next = playlist.optJSONObject(index);
        if (next == null || next.optLong("id") == id) return;
        savePosition();
        videoGeneration++;
        info = null;
        id = next.optLong("id");
        titleView.setText(next.optString("name"));
        updateHeartStyle(0);
        markerBtn.setText("标记");
        if (seek != null) seek.setMarkerFractions(null);
        String url = getIntent().getStringExtra("url");
        getIntent().putExtra("url", url.substring(0, url.lastIndexOf('/') + 1) + id);
        updatePlaylistUi();
        open(0);
        loadInfo(0);
        setChrome(true);
    }

    private void editValue(String name, String old, Consumer<String> commit) {
        EditText input = new EditText(this);
        input.setText(old);
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0x88FFFFFF);
        input.selectAll();
        FrameLayout wrap = new FrameLayout(this);
        wrap.setPadding(dp(20), dp(12), dp(20), dp(4));
        wrap.addView(input);
        AlertDialog dialog = new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle(name)
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("保存", (d, i) -> commit.accept(input.getText().toString().trim()))
                .create();
        dialog.setOnDismissListener(d -> applySystemBars());
        dialog.show();
    }

    private void saveCover() {
        if (player == null || info == null || !picture.isAvailable()) {
            notice("尚无可用画面");
            return;
        }
        if (player.isPlaying()) player.pause();
        Bitmap frame = picture.getBitmap(256, Math.max(1, Math.min(512, (int) (256 / aspect))));
        if (frame == null) {
            notice("无法读取当前画面");
            return;
        }
        Bitmap cover = Bitmap.createBitmap(256, 144, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(cover);
        c.drawColor(Color.BLACK);
        float w = Math.min(256, 144 * (float) aspect), h = (float) (w / aspect);
        c.drawBitmap(frame, null, new RectF((256 - w) / 2, (144 - h) / 2, (256 + w) / 2, (144 + h) / 2), new Paint(Paint.FILTER_BITMAP_FLAG));
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        cover.compress(Bitmap.CompressFormat.PNG, 100, out);
        frame.recycle();
        cover.recycle();
        sync("cover", v -> {
            updateInfo(v);
            notice("封面已同步到电脑");
        }, "stamp", info.optJSONArray("stamp"), "png", android.util.Base64.encodeToString(out.toByteArray(), android.util.Base64.NO_WRAP));
    }

    private void releaseHold() {
        if (holding) {
            holding = false;
            if (player != null) player.setRate(speed);
            speedBanner.animate().cancel();
            speedBanner.setVisibility(View.GONE);
        }
    }

    private void release() {
        ui.removeCallbacks(tick);
        releaseHold();
        abandonAudioFocus();
        if (player != null) {
            player.setEventListener(null);
            player.stop();
            player.getVLCVout().detachViews();
            player.release();
            player = null;
        }
        if (descriptor != null) {
            try {
                descriptor.close();
            } catch (java.io.IOException ignored) {
            }
            descriptor = null;
        }
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        updateOrientationUi();
        applySystemBars();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) applySystemBars();
    }

    @Override
    public void onBackPressed() {
        if (activeDrawer != DRAWER_NONE) {
            closeDrawer();
        } else if (locked) {
            flashLockButton();
        } else if (isLandscape() && enteredLandscape) {
            toggleFullscreen();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        foreground = true;
        applySystemBars();
    }

    @Override
    protected void onPause() {
        foreground = false;
        releaseHold();
        savePosition();
        if (player != null && player.isPlaying()) player.pause();
        super.onPause();
    }

    @Override
    protected void onSaveInstanceState(Bundle b) {
        super.onSaveInstanceState(b);
        if (player != null) b.putLong("position", player.getTime());
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacks(hideChrome);
        ui.removeCallbacks(hideLockOnly);
        ui.removeCallbacks(hideHudTask);
        release();
        if (engine != null) engine.release();
        if (api != null) api.close();
        super.onDestroy();
    }

    /** Crisp vector icons rendered directly on Canvas with zero external assets. */
    private static final class IconView extends View {
        static final int BACK = 1;
        static final int PLAY = 2;
        static final int PAUSE = 3;
        static final int REPLAY = 4;
        static final int NEXT = 5;
        static final int REW10 = 6;
        static final int FWD10 = 7;
        static final int FULLSCREEN = 8;
        static final int EXIT_FULLSCREEN = 9;
        static final int LOCK = 10;
        static final int UNLOCK = 11;
        static final int MORE = 12;

        private final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();
        private final RectF oval = new RectF();
        private int kind;

        IconView(Context ctx, int kind, int color) {
            super(ctx);
            this.kind = kind;
            stroke.setStyle(Paint.Style.STROKE);
            stroke.setStrokeCap(Paint.Cap.ROUND);
            stroke.setStrokeJoin(Paint.Join.ROUND);
            fill.setStyle(Paint.Style.FILL);
            text.setTextAlign(Paint.Align.CENTER);
            text.setTypeface(Typeface.DEFAULT_BOLD);
            setTint(color);
        }

        void setKind(int k) {
            if (kind != k) {
                kind = k;
                invalidate();
            }
        }

        void setTint(int color) {
            stroke.setColor(color);
            fill.setColor(color);
            text.setColor(color);
            invalidate();
        }

        @Override
        protected void onDraw(Canvas c) {
            float w = getWidth(), h = getHeight();
            float s = Math.min(w, h);
            if (s <= 0) return;
            float cx = w / 2f, cy = h / 2f;
            stroke.setStrokeWidth(Math.max(2f, s * 0.1f));
            path.reset();

            switch (kind) {
                case BACK:
                    path.moveTo(cx + s * 0.14f, cy - s * 0.3f);
                    path.lineTo(cx - s * 0.16f, cy);
                    path.lineTo(cx + s * 0.14f, cy + s * 0.3f);
                    c.drawPath(path, stroke);
                    break;
                case PLAY:
                    path.moveTo(cx - s * 0.2f, cy - s * 0.32f);
                    path.lineTo(cx + s * 0.34f, cy);
                    path.lineTo(cx - s * 0.2f, cy + s * 0.32f);
                    path.close();
                    c.drawPath(path, fill);
                    break;
                case PAUSE: {
                    float bw = s * 0.17f, bh = s * 0.56f, gap = s * 0.12f, r = bw * 0.4f;
                    oval.set(cx - gap - bw, cy - bh / 2f, cx - gap, cy + bh / 2f);
                    c.drawRoundRect(oval, r, r, fill);
                    oval.set(cx + gap, cy - bh / 2f, cx + gap + bw, cy + bh / 2f);
                    c.drawRoundRect(oval, r, r, fill);
                    break;
                }
                case REPLAY: {
                    float rad = s * 0.3f;
                    oval.set(cx - rad, cy - rad, cx + rad, cy + rad);
                    c.drawArc(oval, -50, 290, false, stroke);
                    path.moveTo(cx + rad * 0.55f, cy - rad * 1.15f);
                    path.lineTo(cx + rad * 0.72f, cy - rad * 0.52f);
                    path.lineTo(cx + rad * 0.1f, cy - rad * 0.65f);
                    c.drawPath(path, stroke);
                    break;
                }
                case NEXT:
                    path.moveTo(cx - s * 0.32f, cy - s * 0.26f);
                    path.lineTo(cx + s * 0.1f, cy);
                    path.lineTo(cx - s * 0.32f, cy + s * 0.26f);
                    path.close();
                    c.drawPath(path, fill);
                    c.drawLine(cx + s * 0.24f, cy - s * 0.25f, cx + s * 0.24f, cy + s * 0.25f, stroke);
                    break;
                case REW10:
                case FWD10: {
                    boolean fwd = kind == FWD10;
                    float rad = s * 0.35f;
                    oval.set(cx - rad, cy - rad, cx + rad, cy + rad);
                    c.drawArc(oval, fwd ? -85 : -95, fwd ? 265 : -265, false, stroke);
                    float ax = cx + (fwd ? rad * 0.22f : -rad * 0.22f);
                    float ay = cy - rad;
                    float dir = fwd ? 1f : -1f;
                    path.moveTo(ax - dir * s * 0.14f, ay - s * 0.11f);
                    path.lineTo(ax + dir * s * 0.05f, ay);
                    path.lineTo(ax - dir * s * 0.14f, ay + s * 0.11f);
                    c.drawPath(path, stroke);
                    text.setTextSize(s * 0.36f);
                    Paint.FontMetrics fm = text.getFontMetrics();
                    c.drawText("10", cx, cy - (fm.ascent + fm.descent) / 2f + s * 0.04f, text);
                    break;
                }
                case FULLSCREEN: {
                    float a = s * 0.34f, b = s * 0.13f;
                    c.drawLine(cx - a, cy - b, cx - a, cy - a, stroke);
                    c.drawLine(cx - a, cy - a, cx - b, cy - a, stroke);
                    c.drawLine(cx + b, cy - a, cx + a, cy - a, stroke);
                    c.drawLine(cx + a, cy - a, cx + a, cy - b, stroke);
                    c.drawLine(cx - a, cy + b, cx - a, cy + a, stroke);
                    c.drawLine(cx - a, cy + a, cx - b, cy + a, stroke);
                    c.drawLine(cx + b, cy + a, cx + a, cy + a, stroke);
                    c.drawLine(cx + a, cy + a, cx + a, cy + b, stroke);
                    break;
                }
                case EXIT_FULLSCREEN: {
                    float a = s * 0.34f, b = s * 0.12f;
                    c.drawLine(cx - a, cy - b, cx - b, cy - b, stroke);
                    c.drawLine(cx - b, cy - b, cx - b, cy - a, stroke);
                    c.drawLine(cx + a, cy - b, cx + b, cy - b, stroke);
                    c.drawLine(cx + b, cy - b, cx + b, cy - a, stroke);
                    c.drawLine(cx - a, cy + b, cx - b, cy + b, stroke);
                    c.drawLine(cx - b, cy + b, cx - b, cy + a, stroke);
                    c.drawLine(cx + a, cy + b, cx + b, cy + b, stroke);
                    c.drawLine(cx + b, cy + b, cx + b, cy + a, stroke);
                    break;
                }
                case LOCK:
                case UNLOCK: {
                    float bw = s * 0.56f, bh = s * 0.4f;
                    oval.set(cx - bw / 2f, cy - s * 0.04f, cx + bw / 2f, cy - s * 0.04f + bh);
                    c.drawRoundRect(oval, s * 0.09f, s * 0.09f, stroke);
                    float sr = s * 0.17f;
                    oval.set(cx - sr, cy - s * 0.36f, cx + sr, cy - s * 0.36f + sr * 2f);
                    if (kind == LOCK) {
                        c.drawArc(oval, 180, 180, false, stroke);
                        c.drawLine(cx - sr, cy - s * 0.19f, cx - sr, cy - s * 0.04f, stroke);
                        c.drawLine(cx + sr, cy - s * 0.19f, cx + sr, cy - s * 0.04f, stroke);
                    } else {
                        c.drawArc(oval, 180, 145, false, stroke);
                        c.drawLine(cx - sr, cy - s * 0.19f, cx - sr, cy - s * 0.04f, stroke);
                    }
                    c.drawCircle(cx, cy + s * 0.16f, s * 0.055f, fill);
                    break;
                }
                case MORE: {
                    float r = s * 0.09f, d = s * 0.27f;
                    c.drawCircle(cx - d, cy, r, fill);
                    c.drawCircle(cx, cy, r, fill);
                    c.drawCircle(cx + d, cy, r, fill);
                    break;
                }
            }
        }
    }

    /** SeekBar that renders golden chapter dots for saved video markers. */
    private static final class MarkerSeekBar extends SeekBar {
        private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private float[] markerFractions;

        MarkerSeekBar(Context ctx) {
            super(ctx);
            dotPaint.setColor(0xFFFFD166);
            dotPaint.setStyle(Paint.Style.FILL);
        }

        void setMarkerFractions(float[] fractions) {
            this.markerFractions = fractions;
            invalidate();
        }

        @Override
        protected synchronized void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            if (markerFractions == null || markerFractions.length == 0) return;
            int trackLeft = getPaddingLeft();
            int trackWidth = getWidth() - getPaddingLeft() - getPaddingRight();
            if (trackWidth <= 0) return;
            float cy = getHeight() / 2f;
            float r = Math.max(3f, getResources().getDisplayMetrics().density * 2.8f);
            for (float f : markerFractions) {
                float cx = trackLeft + trackWidth * f;
                canvas.drawCircle(cx, cy, r, dotPaint);
            }
        }
    }
}
