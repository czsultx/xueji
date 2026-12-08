package cn.xueji.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.view.View;

/** Crisp vector icons rendered directly on Canvas with zero external drawable assets. */
final class IconView extends View {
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
