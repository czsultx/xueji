package cn.xueji.mobile;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;

/** Encapsulates Android media audio focus acquisition and release. */
final class PlayerAudioFocus {
    private final AudioManager audio;
    private final Runnable onFocusLost;
    private AudioFocusRequest focusRequest;
    private boolean hasFocus;

    PlayerAudioFocus(Context ctx, Runnable onFocusLost) {
        this.audio = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        this.onFocusLost = onFocusLost;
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
                                onFocusLost.run();
                            }
                        })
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
                hasFocus = false;
            }
        } catch (Throwable ignored) {
        }
    }
}
