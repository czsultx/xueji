package cn.xueji.mobile;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ClipDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Stateless UI widget and drawable factories used by Player. */
final class PlayerUi {
    private PlayerUi() {}

    static TextView createPillButton(Context ctx, String text, int bgColor, int strokeColor, View.OnClickListener click) {
        TextView tv = new TextView(ctx);
        tv.setText(text);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setGravity(Gravity.CENTER);
        tv.setSingleLine(true);
        tv.setPadding(UiUtils.dp(ctx, 9), UiUtils.dp(ctx, 6), UiUtils.dp(ctx, 9), UiUtils.dp(ctx, 6));
        tv.setBackground(UiUtils.withRipple(UiUtils.roundRect(ctx, bgColor, 16, strokeColor), 0x38FFFFFF));
        tv.setOnClickListener(click);
        return tv;
    }

    static FrameLayout createIconCircle(Context ctx, IconView icon, int sizeDp, int iconSizeDp,
                                        int bgColor, int strokeColor, Runnable onClick) {
        FrameLayout box = new FrameLayout(ctx);
        box.setBackground(UiUtils.withRipple(UiUtils.circleBg(ctx, bgColor, strokeColor), 0x38FFFFFF));
        box.setClickable(true);
        box.setFocusable(true);
        box.addView(icon, new FrameLayout.LayoutParams(
                UiUtils.dp(ctx, iconSizeDp), UiUtils.dp(ctx, iconSizeDp), Gravity.CENTER));
        box.setOnClickListener(v -> onClick.run());
        box.setLayoutParams(new LinearLayout.LayoutParams(UiUtils.dp(ctx, sizeDp), UiUtils.dp(ctx, sizeDp)));
        return box;
    }

    static Drawable createSeekProgressDrawable(Context ctx, int accentColor) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(0x45FFFFFF);
        bg.setCornerRadius(UiUtils.dpf(ctx, 3));
        GradientDrawable fg = new GradientDrawable();
        fg.setColor(accentColor);
        fg.setCornerRadius(UiUtils.dpf(ctx, 3));
        ClipDrawable progress = new ClipDrawable(fg, Gravity.START, ClipDrawable.HORIZONTAL);
        LayerDrawable layers = new LayerDrawable(new Drawable[]{bg, progress});
        layers.setId(0, android.R.id.background);
        layers.setId(1, android.R.id.progress);
        int h = UiUtils.dp(ctx, 4);
        layers.setLayerHeight(0, h);
        layers.setLayerHeight(1, h);
        layers.setLayerGravity(0, Gravity.CENTER_VERTICAL);
        layers.setLayerGravity(1, Gravity.CENTER_VERTICAL);
        return layers;
    }

    static Drawable createSeekThumb(Context ctx, int accentColor) {
        GradientDrawable outer = new GradientDrawable();
        outer.setShape(GradientDrawable.OVAL);
        outer.setColor(0x557386FF);
        outer.setSize(UiUtils.dp(ctx, 20), UiUtils.dp(ctx, 20));
        GradientDrawable inner = new GradientDrawable();
        inner.setShape(GradientDrawable.OVAL);
        inner.setColor(Color.WHITE);
        inner.setStroke(UiUtils.dp(ctx, 3), accentColor);
        inner.setSize(UiUtils.dp(ctx, 13), UiUtils.dp(ctx, 13));
        LayerDrawable thumb = new LayerDrawable(new Drawable[]{outer, inner});
        thumb.setLayerGravity(0, Gravity.CENTER);
        thumb.setLayerGravity(1, Gravity.CENTER);
        return thumb;
    }
}
