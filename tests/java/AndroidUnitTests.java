package cn.xueji.mobile;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLConnection;
import java.net.URLStreamHandler;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

/** Pure-JVM unit tests for Android helper logic and LibraryFile.RangeClient (socket-free & deterministic). */
public final class AndroidUnitTests {
    private static int passed = 0;

    private static void assertTrue(boolean cond, String msg) {
        if (!cond) throw new AssertionError("Assertion failed: " + msg);
        passed++;
    }

    private static void assertEquals(Object expected, Object actual, String msg) {
        if (expected == null ? actual != null : !expected.equals(actual)) {
            throw new AssertionError(msg + " — expected: <" + expected + ">, actual: <" + actual + ">");
        }
        passed++;
    }

    private static void testNormalizeLanAddress() {
        assertEquals("192.168.1.10:8080", Main.normalizeLanAddress("192.168.1.10:8080"), "192.168");
        assertEquals("10.0.0.1:80", Main.normalizeLanAddress("10.0.0.1:80"), "10.x");
        assertEquals("172.16.0.1:65535", Main.normalizeLanAddress("172.16.0.1:65535"), "172.16");
        assertEquals("172.31.255.254:1", Main.normalizeLanAddress("172.31.255.254:1"), "172.31");
        assertEquals("169.254.1.2:8080", Main.normalizeLanAddress("169.254.1.2:8080"), "link-local");

        String[] bad = {
            null, "", "010.0.0.1:8080", "192.168.01.1:8080", "8.8.8.8:8080",
            "127.0.0.1:8080", "172.15.0.1:8080", "172.32.0.1:8080",
            "192.168.1.10:0", "192.168.1.10:65536", "192.168.1.256:8080", "http://192.168.1.10:8080"
        };
        for (String s : bad) {
            assertEquals(null, Main.normalizeLanAddress(s), "reject " + s);
        }
    }

    private static void testSafeDownloadName() {
        String a = Main.safeDownloadName("../../evil:name*.mkv");
        assertTrue(a.endsWith(".mkv"), "keeps .mkv: " + a);
        assertTrue(!a.contains("/") && !a.contains("\\") && !a.contains(":") && !a.contains("*"), "sanitized: " + a);
        String b = Main.safeDownloadName(null);
        assertTrue(b.endsWith(".mp4"), "null defaults .mp4: " + b);
        String longName = "a".repeat(120) + ".mp4";
        String c = Main.safeDownloadName(longName);
        assertTrue(c.length() <= 80 && c.endsWith(".mp4"), "caps long stem: " + c);
    }

    private static void testUiFormatting() {
        assertEquals("00:00", UiUtils.formatTime(0), "0ms");
        assertEquals("00:00", UiUtils.formatTime(-500), "negative ms");
        assertEquals("01:05", UiUtils.formatTime(65_000), "65s");
        assertEquals("1:01:01", UiUtils.formatTime(3_661_000), "1h1m1s");

        assertEquals("1.0×", UiUtils.formatSpeed(1.0f), "1x");
        assertEquals("1.25×", UiUtils.formatSpeed(1.25f), "1.25x");
        assertEquals("1.5×", UiUtils.formatSpeed(1.5f), "1.5x");
        assertEquals("2.0×", UiUtils.formatSpeed(2.0f), "2x");
    }

    private static void testSubtitleOverlayHelper() {
        List<SubtitleOverlayHelper.Cue> raw = Arrays.asList(
                new SubtitleOverlayHelper.Cue(5000, 8000, "Second line", "第二句"),
                new SubtitleOverlayHelper.Cue(1000, 4500, "Outer long cue", "外层长句"),
                new SubtitleOverlayHelper.Cue(2000, 3000, "Inner cue", "内层短句"),
                new SubtitleOverlayHelper.Cue(9000, 10000, "中文原句", "中文原句")
        );
        List<SubtitleOverlayHelper.Cue> sorted = SubtitleOverlayHelper.sortCues(raw);
        assertEquals(1000L, sorted.get(0).startMs, "sorted first");
        assertEquals(2000L, sorted.get(1).startMs, "sorted second");
        assertEquals(5000L, sorted.get(2).startMs, "sorted third");
        assertEquals(9000L, sorted.get(3).startMs, "sorted fourth");

        assertEquals(null, SubtitleOverlayHelper.findCueAt(sorted, 500), "before first");
        assertEquals("外层长句", SubtitleOverlayHelper.findCueAt(sorted, 1000).trans, "exact start");
        assertEquals("内层短句", SubtitleOverlayHelper.findCueAt(sorted, 2500).trans, "overlapping inner");
        assertEquals("外层长句", SubtitleOverlayHelper.findCueAt(sorted, 4000).trans, "after inner resumes outer");
        assertEquals(null, SubtitleOverlayHelper.findCueAt(sorted, 4800), "gap between cues");
        assertEquals("第二句", SubtitleOverlayHelper.findCueAt(sorted, 8000).trans, "exact end");
        assertEquals(null, SubtitleOverlayHelper.findCueAt(sorted, 12000), "after last");

        SubtitleOverlayHelper.Cue c = sorted.get(2);
        String[] off = SubtitleOverlayHelper.formatLines(c, "off");
        assertEquals("", off[0], "off top");
        assertEquals("", off[1], "off bot");

        String[] bi = SubtitleOverlayHelper.formatLines(c, "bilingual");
        assertEquals("第二句", bi[0], "bilingual top");
        assertEquals("Second line", bi[1], "bilingual bot");

        String[] trOnly = SubtitleOverlayHelper.formatLines(c, "translated");
        assertEquals("第二句", trOnly[0], "translated top");
        assertEquals("", trOnly[1], "translated bot");

        String[] origOnly = SubtitleOverlayHelper.formatLines(c, "original");
        assertEquals("Second line", origOnly[0], "original top");
        assertEquals("", origOnly[1], "original bot");

        // Identical orig & trans dedups bottom line
        String[] same = SubtitleOverlayHelper.formatLines(sorted.get(3), "bilingual");
        assertEquals("中文原句", same[0], "same top");
        assertEquals("", same[1], "same dedup bot");
    }

    private static final class MockHttpConn extends HttpURLConnection {
        private final int status;
        private final Map<String, String> respHeaders;
        private final byte[] body;
        private final boolean truncateEarly;

        MockHttpConn(URL u, int status, Map<String, String> headers, byte[] body, boolean truncateEarly) {
            super(u);
            this.status = status;
            this.respHeaders = headers;
            this.body = body;
            this.truncateEarly = truncateEarly;
        }

        @Override public void disconnect() {}
        @Override public boolean usingProxy() { return false; }
        @Override public void connect() {}
        @Override public int getResponseCode() { return status; }
        @Override public String getHeaderField(String name) { return respHeaders.get(name); }
        @Override public InputStream getInputStream() throws IOException {
            if (truncateEarly) {
                return new ByteArrayInputStream(Arrays.copyOf(body, Math.min(32, body.length)));
            }
            return new ByteArrayInputStream(body);
        }
    }

    private static void testRangeClientInMemory() throws Exception {
        final byte[] payload = new byte[400 * 1024];
        for (int i = 0; i < payload.length; i++) payload[i] = (byte) (i * 31 + 7);

        final AtomicInteger reqCount = new AtomicInteger(0);
        final AtomicInteger fail503Once = new AtomicInteger(1);
        final AtomicInteger truncateOnce = new AtomicInteger(0);

        URLStreamHandler handler = new URLStreamHandler() {
            @Override
            protected URLConnection openConnection(URL u) {
                return new HttpURLConnection(u) {
                    private final Map<String, String> reqProps = new HashMap<>();
                    private MockHttpConn delegate;

                    @Override public void setRequestProperty(String key, String value) { reqProps.put(key, value); }
                    @Override public void disconnect() {}
                    @Override public boolean usingProxy() { return false; }
                    @Override public void connect() {}

                    private MockHttpConn resolve() {
                        if (delegate != null) return delegate;
                        reqCount.incrementAndGet();
                        Map<String, String> hdrs = new HashMap<>();
                        if ("/video/401".equals(u.getPath())) {
                            delegate = new MockHttpConn(u, 401, hdrs, new byte[0], false);
                            return delegate;
                        }
                        if ("/video/badcr".equals(u.getPath())) {
                            hdrs.put("Content-Range", "bytes 0-99/notanumber");
                            delegate = new MockHttpConn(u, 206, hdrs, new byte[100], false);
                            return delegate;
                        }
                        if (fail503Once.getAndDecrement() > 0) {
                            delegate = new MockHttpConn(u, 503, hdrs, new byte[0], false);
                            return delegate;
                        }
                        String range = reqProps.get("Range");
                        long start = 0;
                        if (range != null && range.startsWith("bytes=")) {
                            String spec = range.substring(6);
                            start = Long.parseLong(spec.substring(0, spec.indexOf('-')));
                        }
                        if (start >= payload.length) {
                            hdrs.put("Content-Range", "bytes */" + payload.length);
                            delegate = new MockHttpConn(u, 416, hdrs, new byte[0], false);
                            return delegate;
                        }
                        hdrs.put("Content-Range", "bytes " + start + "-" + (payload.length - 1) + "/" + payload.length);
                        byte[] slice = Arrays.copyOfRange(payload, (int) start, payload.length);
                        boolean trunc = truncateOnce.getAndDecrement() > 0;
                        delegate = new MockHttpConn(u, 206, hdrs, slice, trunc);
                        return delegate;
                    }

                    @Override public int getResponseCode() { return resolve().getResponseCode(); }
                    @Override public String getHeaderField(String name) { return resolve().getHeaderField(name); }
                    @Override public InputStream getInputStream() throws IOException { return resolve().getInputStream(); }
                };
            }
        };

        URL videoUrl = new URL("http", "192.168.1.10", 8080, "/video/1", handler);
        LibraryFile.RangeClient rc = new LibraryFile.RangeClient(videoUrl, "session=ok");
        try {
            // 1. Transient 503 auto-retries and resolves size
            assertEquals((long) payload.length, rc.getSize(), "size after 503 retry");
            assertEquals(2, reqCount.get(), "1 transient 503 + 1 success");

            // 2. Read head block
            byte[] head = new byte[1024];
            assertEquals(1024, rc.read(0, 1024, head), "read head");
            assertTrue(Arrays.equals(head, Arrays.copyOfRange(payload, 0, 1024)), "head bytes match");

            // 3. Re-reading head hits LRU probe cache with ZERO extra HTTP requests
            int beforeCache = reqCount.get();
            byte[] cachedSlice = new byte[512];
            assertEquals(512, rc.read(128, 512, cachedSlice), "read cached slice");
            assertTrue(Arrays.equals(cachedSlice, Arrays.copyOfRange(payload, 128, 640)), "cached slice matches");
            assertEquals(beforeCache, reqCount.get(), "cache avoided HTTP request");

            // 4. Forward skip of 100 KB (<= 256 KB) reuses open stream with ZERO extra HTTP requests
            byte[] skipped = new byte[256];
            int skipOff = 1024 + 100 * 1024;
            assertEquals(256, rc.read(skipOff, 256, skipped), "forward skip read");
            assertTrue(Arrays.equals(skipped, Arrays.copyOfRange(payload, skipOff, skipOff + 256)), "skip bytes match");
            assertEquals(beforeCache, reqCount.get(), "forward skip reused stream");

            // 5. Premature EOF mid-read transparently retries from remaining offset and returns exact bytes!
            truncateOnce.set(1);
            byte[] tail = new byte[2048];
            int tailOff = payload.length - 4096;
            assertEquals(2048, rc.read(tailOff, 2048, tail), "read recovers from premature EOF");
            assertTrue(Arrays.equals(tail, Arrays.copyOfRange(payload, tailOff, tailOff + 2048)), "recovered bytes match");

            // 6. Fatal 401 does NOT retry
            int before401 = reqCount.get();
            URL url401 = new URL("http", "192.168.1.10", 8080, "/video/401", handler);
            LibraryFile.RangeClient unauth = new LibraryFile.RangeClient(url401, "session=bad");
            boolean threw401 = false;
            try { unauth.getSize(); } catch (IOException e) { threw401 = true; } finally { unauth.release(); }
            assertTrue(threw401, "401 throws IOException");
            assertEquals(before401 + 1, reqCount.get(), "401 did not retry");

            // 7. Malformed Content-Range throws IOException cleanly (no unhandled NumberFormatException)
            URL urlBadCr = new URL("http", "192.168.1.10", 8080, "/video/badcr", handler);
            LibraryFile.RangeClient badCr = new LibraryFile.RangeClient(urlBadCr, "session=ok");
            boolean threwBadCr = false;
            try { badCr.getSize(); } catch (IOException e) { threwBadCr = true; } finally { badCr.release(); }
            assertTrue(threwBadCr, "malformed Content-Range throws IOException");
        } finally {
            rc.release();
        }
    }

    public static void main(String[] args) throws Exception {
        testNormalizeLanAddress();
        testSafeDownloadName();
        testUiFormatting();
        testSubtitleOverlayHelper();
        testRangeClientInMemory();
        System.out.println("AndroidUnitTests OK (" + passed + " assertions passed)");
    }
}
