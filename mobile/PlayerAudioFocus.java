package cn.xueji.mobile;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.os.Handler;
import android.os.Looper;

import java.util.function.Consumer;

/** Encapsulates Android media audio focus acquisition, ducking, and release. */
final class PlayerAudioFocus {
    private final AudioManager audio;
    private final Runnable onFocusLost;
    private final Consumer<Boolean> onDuckChanged;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private AudioFocusRequest focusRequest;
    private boolean hasFocus;

    PlayerAudioFocus(Context ctx, Runnable onFocusLost) {
        this(ctx, onFocusLost, null);
    }

    PlayerAudioFocus(Context ctx, Runnable onFocusLost, Consumer<Boolean> onDuckChanged) {
        this.audio = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        this.onFocusLost = onFocusLost;
        this.onDuckChanged = onDuckChanged;
    }

    AudioManager manager() {
        return audio;
    }

    void request() {
        try {
            if (audio == null || hasFocus) return;
            if (focusRequest == null) {
                AudioAttributes attrs = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                        .build();
                focusRequest = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                        .setAudioAttributes(attrs)
                        .setOnAudioFocusChangeListener(change -> {
                            if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
                                hasFocus = false;
                                if (onDuckChanged != null) onDuckChanged.accept(false);
                                onFocusLost.run();
                            } else if (change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) {
                                if (onDuckChanged != null) onDuckChanged.accept(true);
                            } else if (change == AudioManager.AUDIOFOCUS_GAIN) {
                                hasFocus = true;
                                if (onDuckChanged != null) onDuckChanged.accept(false);
                            }
                        }, mainHandler)
                        .build();
            }
            hasFocus = audio.requestAudioFocus(focusRequest) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
        } catch (Throwable ignored) {
        }
    }

    void abandon() {
        try {
            if (audio != null && focusRequest != null && hasFocus) {
                audio.abandonAudioFocusRequest(focusRequest);
            }
            hasFocus = false;
        } catch (Throwable ignored) {
        }
    }
}
