package cn.xueji.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.widget.SeekBar;

/** SeekBar that renders golden chapter dots for saved markers and optional A-B loop range. */
final class MarkerSeekBar extends SeekBar {
    private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint loopRangePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint loopTickPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private float[] markerFractions;
    private float loopAFrac = -1f;
    private float loopBFrac = -1f;

    MarkerSeekBar(Context ctx) {
        super(ctx);
        dotPaint.setColor(0xFFFFD166);
        dotPaint.setStyle(Paint.Style.FILL);
        loopRangePaint.setColor(0xAA2DD4BF);
        loopRangePaint.setStyle(Paint.Style.FILL);
        loopTickPaint.setColor(0xFF5EEAD4);
        loopTickPaint.setStyle(Paint.Style.FILL);
    }

    void setMarkerFractions(float[] fractions) {
        this.markerFractions = fractions;
        invalidate();
    }

    void setLoopFractions(float aFrac, float bFrac) {
        this.loopAFrac = aFrac;
        this.loopBFrac = bFrac;
        invalidate();
    }

    @Override
    protected synchronized void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        int trackLeft = getPaddingLeft();
        int trackWidth = getWidth() - getPaddingLeft() - getPaddingRight();
        if (trackWidth <= 0) return;
        float cy = getHeight() / 2f;
        float density = getResources().getDisplayMetrics().density;

        if (loopAFrac >= 0f && loopBFrac > loopAFrac && loopBFrac <= 1f) {
            float ax = trackLeft + trackWidth * loopAFrac;
            float bx = trackLeft + trackWidth * loopBFrac;
            float halfH = Math.max(2f, density * 2.5f);
            canvas.drawRoundRect(ax, cy - halfH, bx, cy + halfH, halfH, halfH, loopRangePaint);
        }
        if (loopAFrac >= 0f && loopAFrac <= 1f) {
            float ax = trackLeft + trackWidth * loopAFrac;
            float halfW = Math.max(1.5f, density * 1.3f);
            float halfH = Math.max(5f, density * 5.5f);
            canvas.drawRoundRect(ax - halfW, cy - halfH, ax + halfW, cy + halfH, halfW, halfW, loopTickPaint);
        }
        if (loopBFrac >= 0f && loopBFrac <= 1f) {
            float bx = trackLeft + trackWidth * loopBFrac;
            float halfW = Math.max(1.5f, density * 1.3f);
            float halfH = Math.max(5f, density * 5.5f);
            canvas.drawRoundRect(bx - halfW, cy - halfH, bx + halfW, cy + halfH, halfW, halfW, loopTickPaint);
        }

        if (markerFractions == null || markerFractions.length == 0) return;
        float r = Math.max(3f, density * 2.8f);
        for (float f : markerFractions) {
            float cx = trackLeft + trackWidth * f;
            canvas.drawCircle(cx, cy, r, dotPaint);
        }
    }
}
