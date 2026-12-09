package cn.xueji.mobile;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;

import java.util.Locale;

/** Shared UI, formatting, and system-bar helpers used by Main and Player activities. */
final class UiUtils {
    private UiUtils() {}

    static int dp(Context ctx, int n) {
        return Math.round(n * ctx.getResources().getDisplayMetrics().density);
    }

    static float dpf(Context ctx, float n) {
        return n * ctx.getResources().getDisplayMetrics().density;
    }

    static GradientDrawable roundRect(Context ctx, int fillColor, int radiusDp, int strokeColor) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fillColor);
        d.setCornerRadius(dpf(ctx, radiusDp));
        if (strokeColor != 0) {
            d.setStroke(Math.max(1, dp(ctx, 1)), strokeColor);
        }
        return d;
    }

    static GradientDrawable circleBg(Context ctx, int fillColor, int strokeColor) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(fillColor);
        if (strokeColor != 0) {
            d.setStroke(Math.max(1, dp(ctx, 1)), strokeColor);
        }
        return d;
    }

    static Drawable withRipple(Drawable bg, int rippleColor) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), bg, null);
    }

    static String formatTime(long ms) {
        long s = Math.max(0, ms) / 1000;
        return s >= 3600
                ? String.format(Locale.ROOT, "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60)
                : String.format(Locale.ROOT, "%02d:%02d", s / 60, s % 60);
    }

    static String formatSpeed(float rate) {
        if (Math.abs(rate - Math.round(rate)) < 0.01f) {
            return Math.round(rate) + ".0×";
        }
        return String.format(Locale.ROOT, "%.2f", rate).replaceAll("0+$", "") + "×";
    }

    static void applyImmersiveSystemBars(Activity activity, boolean immersive) {
        applyImmersiveSystemBars(activity, immersive, false);
    }

    static void applyImmersiveSystemBars(Activity activity, boolean immersive, boolean darkBars) {
        try {
            Window w = activity.getWindow();
            if (w == null) return;
            if (Build.VERSION.SDK_INT >= 28) {
                WindowManager.LayoutParams lp = w.getAttributes();
                lp.layoutInDisplayCutoutMode = immersive
                        ? WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
                        : WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_DEFAULT;
                w.setAttributes(lp);
            }
            if (w.peekDecorView() == null) return;
            if (Build.VERSION.SDK_INT >= 30) {
                if (immersive) {
                    w.setDecorFitsSystemWindows(false);
                } else if (Build.VERSION.SDK_INT < 35) {
                    w.setDecorFitsSystemWindows(true);
                }
                WindowInsetsController ctrl = w.getInsetsController();
                if (ctrl != null) {
                    if (immersive) {
                        ctrl.hide(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                        ctrl.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                    } else {
                        ctrl.show(WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars());
                        ctrl.setSystemBarsAppearance(
                                darkBars ? 0 : WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS,
                                WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS);
                    }
                }
            } else {
                w.getDecorView().setSystemUiVisibility(immersive
                        ? (View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                                | View.SYSTEM_UI_FLAG_FULLSCREEN
                                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY)
                        : (darkBars ? 0 : View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR));
            }
        } catch (Throwable ignored) {
        }
    }
}
