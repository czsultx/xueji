package cn.xueji.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.widget.SeekBar;

/** SeekBar that renders golden chapter dots for saved video markers. */
final class MarkerSeekBar extends SeekBar {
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
