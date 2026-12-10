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

        final AtomicInteger headCount = new AtomicInteger(0);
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
                        if ("HEAD".equals(getRequestMethod())) {
                            headCount.incrementAndGet();
                            hdrs.put("Content-Length", String.valueOf(payload.length));
                            hdrs.put("ETag", "\"v1\"");
                            delegate = new MockHttpConn(u, 200, hdrs, new byte[0], false);
                            return delegate;
                        }
                        if ("/video/changed".equals(u.getPath())) {
                            String range = reqProps.get("Range");
                            if (range != null && !"bytes=0-".equals(range) && "\"v1\"".equals(reqProps.get("If-Range"))) {
                                hdrs.put("Content-Length", String.valueOf(payload.length));
                                hdrs.put("ETag", "\"v2\"");
                                delegate = new MockHttpConn(u, 200, hdrs, payload, false);
                                return delegate;
                            }
                            hdrs.put("Content-Range", "bytes 0-" + (payload.length - 1) + "/" + payload.length);
                            hdrs.put("ETag", "\"v1\"");
                            delegate = new MockHttpConn(u, 206, hdrs, payload, false);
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
                        hdrs.put("ETag", "\"v1\"");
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
            // 1. Transient 503 auto-retries and resolves size via HEAD
            assertEquals((long) payload.length, rc.getSize(), "size after 503 retry");
            assertEquals(2, reqCount.get(), "1 transient 503 + 1 HEAD success");
            assertEquals(1, headCount.get(), "HEAD probed size without GET body");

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

            // 8. 200 full-entity response on non-zero Range (file changed / If-Range mismatch) fails fast without retrying
            URL urlChanged = new URL("http", "192.168.1.10", 8080, "/video/changed", handler);
            LibraryFile.RangeClient changedRc = new LibraryFile.RangeClient(urlChanged, "session=ok");
            try {
                assertEquals((long) payload.length, changedRc.getSize(), "initial HEAD size");
                int beforeChanged = reqCount.get();
                boolean threwChanged = false;
                byte[] buf = new byte[128];
                try {
                    changedRc.read(1024, 128, buf);
                } catch (IOException e) {
                    threwChanged = true;
                }
                assertTrue(threwChanged, "200 on offset > 0 throws FatalHttpException");
                assertEquals(beforeChanged + 1, reqCount.get(), "changed file did not retry");
            } finally {
                changedRc.release();
            }
        } finally {
            rc.release();
        }
    }

    private static void testParseDiscoveryResponse() {
        String[] ok = Main.parseDiscoveryResponse(
                "{\"app\":\"xueji\",\"host\":\"192.168.1.25\",\"port\":8080,\"name\":\"LabPC\"}",
                "192.168.1.25");
        assertTrue(ok != null, "matching senderIp accepted");
        assertEquals("192.168.1.25:8080", ok[0], "normalized host:port");
        assertEquals("LabPC", ok[1], "host display name");

        String[] fallbackHost = Main.parseDiscoveryResponse(
                "{\"app\":\"xueji\",\"port\":8080,\"name\":\"\"}",
                "192.168.1.30");
        assertTrue(fallbackHost != null, "empty host falls back to senderIp");
        assertEquals("192.168.1.30:8080", fallbackHost[0], "fallback senderIp address");
        assertEquals("学迹电脑", fallbackHost[1], "default display name");

        assertEquals(null, Main.parseDiscoveryResponse(
                "{\"app\":\"xueji\",\"host\":\"192.168.1.99\",\"port\":8080}",
                "192.168.1.25"), "reject spoofed sender host");
        assertEquals(null, Main.parseDiscoveryResponse(
                "{\"app\":\"xueji\",\"host\":\"8.8.8.8\",\"port\":8080}",
                "8.8.8.8"), "reject non-LAN IP");
        assertEquals(null, Main.parseDiscoveryResponse(
                "{\"app\":\"other\",\"host\":\"192.168.1.25\",\"port\":8080}",
                "192.168.1.25"), "reject non-xueji app");
    }

    public static void main(String[] args) throws Exception {
        testNormalizeLanAddress();
        testSafeDownloadName();
        testUiFormatting();
        testRangeClientInMemory();
        testParseDiscoveryResponse();
        System.out.println("AndroidUnitTests OK (" + passed + " assertions passed)");
    }
}
