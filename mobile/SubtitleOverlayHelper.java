package cn.xueji.mobile;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Pure-Java subtitle cue storage, O(log N) binary lookup, and bilingual line formatting. */
final class SubtitleOverlayHelper {
    private SubtitleOverlayHelper() {}

    static final class Cue implements Comparable<Cue> {
        final long startMs;
        final long endMs;
        final String orig;
        final String trans;

        Cue(long startMs, long endMs, String orig, String trans) {
            this.startMs = Math.max(0L, startMs);
            this.endMs = Math.max(this.startMs, endMs);
            this.orig = orig == null ? "" : orig.trim();
            this.trans = trans == null ? "" : trans.trim();
        }

        @Override
        public int compareTo(Cue other) {
            int cmp = Long.compare(this.startMs, other.startMs);
            return cmp != 0 ? cmp : Long.compare(this.endMs, other.endMs);
        }
    }

    static List<Cue> sortCues(List<Cue> cues) {
        if (cues == null || cues.isEmpty()) return Collections.emptyList();
        List<Cue> copy = new ArrayList<>(cues);
        Collections.sort(copy);
        return copy;
    }

    /** O(log N) lookup of active cue at posMs (checks up to 2 predecessors for overlapping longer cues). */
    static Cue findCueAt(List<Cue> cues, long posMs) {
        if (cues == null || cues.isEmpty()) return null;
        int lo = 0;
        int hi = cues.size();
        while (lo < hi) {
            int mid = (lo + hi) >>> 1;
            if (cues.get(mid).startMs <= posMs) lo = mid + 1;
            else hi = mid;
        }
        int idx = lo - 1;
        if (idx < 0) return null;
        Cue best = null;
        int start = Math.max(0, idx - 2);
        for (int i = start; i <= idx; i++) {
            Cue c = cues.get(i);
            if (c.startMs <= posMs && posMs <= c.endMs) {
                best = c;
            }
        }
        return best;
    }

    /** Format a cue into [topLine, bottomLine] for display modes: off | bilingual | translated | original. */
    static String[] formatLines(Cue cue, String mode) {
        if (cue == null || mode == null || "off".equals(mode)) {
            return new String[]{"", ""};
        }
        if ("original".equals(mode)) {
            String line = !cue.orig.isEmpty() ? cue.orig : cue.trans;
            return new String[]{line, ""};
        }
        if ("translated".equals(mode)) {
            String line = !cue.trans.isEmpty() ? cue.trans : cue.orig;
            return new String[]{line, ""};
        }
        // bilingual
        String top = !cue.trans.isEmpty() ? cue.trans : cue.orig;
        String bot = (!cue.trans.isEmpty() && !cue.orig.isEmpty() && !cue.trans.equalsIgnoreCase(cue.orig))
                ? cue.orig
                : "";
        return new String[]{top, bot};
    }
}
