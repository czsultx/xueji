package cn.xueji.mobile;

import android.os.Looper;
import android.os.ProxyFileDescriptorCallback;
import android.system.ErrnoException;
import android.system.OsConstants;

import java.io.BufferedInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Arrays;
import java.util.Iterator;
import java.util.LinkedList;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** A seekable, cancellable read-only descriptor backed by the paired PC's HTTP range endpoint. */
final class LibraryFile extends ProxyFileDescriptorCallback {
    private final RangeClient client;
    volatile String problem;

    LibraryFile(URL url, String cookie) {
        this.client = new RangeClient(url, cookie);
    }

    /** Abort any active HTTP stream so LibVLC teardown never stalls waiting on socket read timeout. */
    void cancel() {
        client.cancel();
    }

    private ErrnoException fail(IOException e) {
        if (!client.isCancelled()) {
            problem = e.getMessage();
        }
        client.closeStream();
        return new ErrnoException("read", OsConstants.EIO, e);
    }

    @Override
    public long onGetSize() throws ErrnoException {
        try {
            return client.getSize();
        } catch (IOException e) {
            throw fail(e);
        }
    }

    @Override
    public int onRead(long offset, int size, byte[] data) throws ErrnoException {
        try {
            return client.read(offset, size, data);
        } catch (IOException e) {
            throw fail(e);
        }
    }

    @Override
    public void onRelease() {
        client.release();
        Looper looper = Looper.myLooper();
        if (looper != null) {
            looper.quitSafely();
        }
    }

    /** Pure-Java HTTP Range reader with synchronized cancellation, transient retry, and small probe LRU cache. */
    static final class RangeClient {
        private static final Pattern CONTENT_RANGE = Pattern.compile("bytes ([0-9]+)-([0-9]+)/([0-9]+)");
        private static final long MAX_FORWARD_SKIP = 256 * 1024;
        private static final int CACHE_MAX_BYTES = 128 * 1024;
        private static final int CACHE_MAX_ENTRIES = 8;
        private static final long[] RETRY_BACKOFF_MS = {200L, 500L};

        private static final class FatalHttpException extends IOException {
            FatalHttpException(String message) {
                super(message);
            }
        }

        private static final class CachedChunk {
            final long start;
            final byte[] bytes;

            CachedChunk(long start, byte[] bytes) {
                this.start = start;
                this.bytes = bytes;
            }
        }

        private final URL url;
        private final String cookie;
        private final Object connLock = new Object();
        private final byte[] skipScratch = new byte[16384];
        private final LinkedList<CachedChunk> cache = new LinkedList<>();

        private HttpURLConnection connection;
        private volatile boolean cancelled;
        private InputStream input;
        private long cursor;
        private long length = -1;
        private String etag = null;

        RangeClient(URL url, String cookie) {
            this.url = url;
            this.cookie = cookie;
        }

        boolean isCancelled() {
            return cancelled;
        }

        void cancel() {
            cancelled = true;
            HttpURLConnection active;
            synchronized (connLock) {
                active = connection;
            }
            if (active != null) {
                try {
                    active.disconnect();
                } catch (Exception ignored) {
                }
            }
        }

        void closeStream() {
            HttpURLConnection active;
            synchronized (connLock) {
                active = connection;
                connection = null;
            }
            if (active != null) {
                try {
                    active.disconnect();
                } catch (Exception ignored) {
                }
            }
            if (input != null) {
                try {
                    input.close();
                } catch (IOException ignored) {
                }
                input = null;
            }
        }

        void release() {
            cancel();
            closeStream();
            cache.clear();
        }

        private static long parseLongStrict(String value, String errMsg) throws IOException {
            try {
                long parsed = Long.parseLong(value.trim());
                if (parsed < 0) throw new FatalHttpException(errMsg);
                return parsed;
            } catch (NumberFormatException e) {
                throw new FatalHttpException(errMsg);
            }
        }

        private boolean probeHead() throws IOException {
            if (cancelled) throw new FatalHttpException("已取消读取");
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("HEAD");
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(15000);
            if (cookie != null && !cookie.isEmpty()) {
                conn.setRequestProperty("Cookie", cookie);
            }
            conn.setRequestProperty("Accept-Encoding", "identity");
            try {
                int status = conn.getResponseCode();
                if (status == 401 || status == 403 || status == 404) {
                    throw new FatalHttpException(
                            status == 404 ? "电脑上的视频已移动或磁盘未连接"
                                    : "配对已过期，请返回重新连接电脑");
                }
                if (status == 429 || (status >= 500 && status != 501)) {
                    throw new IOException("电脑读取失败（HTTP " + status + "）");
                }
                if (status == 200) {
                    String cl = conn.getHeaderField("Content-Length");
                    if (cl != null && !cl.trim().isEmpty()) {
                        length = parseLongStrict(cl, "电脑返回的视频大小无效");
                        String serverEtag = conn.getHeaderField("ETag");
                        if (serverEtag != null && !serverEtag.trim().isEmpty()) {
                            etag = serverEtag.trim();
                        }
                        return true;
                    }
                }
                return false;
            } finally {
                try {
                    conn.disconnect();
                } catch (Exception ignored) {
                }
            }
        }

        private void open(long offset) throws IOException {
            if (cancelled) throw new FatalHttpException("已取消读取");
            closeStream();
            HttpURLConnection conn = (HttpURLConnection) url.openConnection();
            synchronized (connLock) {
                if (cancelled) {
                    try {
                        conn.disconnect();
                    } catch (Exception ignored) {
                    }
                    throw new FatalHttpException("已取消读取");
                }
                connection = conn;
            }
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(15000);
            if (cookie != null && !cookie.isEmpty()) {
                conn.setRequestProperty("Cookie", cookie);
            }
            conn.setRequestProperty("Accept-Encoding", "identity");
            if (etag != null && !etag.isEmpty()) {
                conn.setRequestProperty("If-Range", etag);
            }
            conn.setRequestProperty("Range", "bytes=" + offset + "-");
            int status = conn.getResponseCode();
            if (status == 416) {
                String cr = conn.getHeaderField("Content-Range");
                if (cr != null && cr.startsWith("bytes */")) {
                    length = parseLongStrict(cr.substring(8), "电脑返回的视频范围无效");
                    cursor = offset;
                    closeStream();
                    return;
                }
                throw new FatalHttpException("电脑返回的视频范围无效");
            }
            if (status == 200) {
                if (offset > 0) {
                    throw new FatalHttpException("电脑上的视频文件已变更，请重新打开");
                }
                String cl = conn.getHeaderField("Content-Length");
                if (cl == null || cl.trim().isEmpty()) {
                    throw new FatalHttpException("电脑返回的视频大小无效");
                }
                length = parseLongStrict(cl, "电脑返回的视频大小无效");
                String respEtag = conn.getHeaderField("ETag");
                if (respEtag != null && !respEtag.trim().isEmpty()) {
                    etag = respEtag.trim();
                }
                cursor = 0;
                input = new BufferedInputStream(conn.getInputStream(), 131072);
                return;
            }
            if (status != 206) {
                if (status == 401 || status == 403 || status == 404) {
                    throw new FatalHttpException(
                            status == 404 ? "电脑上的视频已移动或磁盘未连接"
                                    : "配对已过期，请返回重新连接电脑");
                }
                throw new IOException("电脑读取失败（HTTP " + status + "）");
            }
            String header = conn.getHeaderField("Content-Range");
            Matcher range = CONTENT_RANGE.matcher(header == null ? "" : header);
            if (!range.matches() || parseLongStrict(range.group(1), "电脑返回的视频范围无效") != offset) {
                throw new FatalHttpException("电脑返回的视频范围无效");
            }
            String respEtag = conn.getHeaderField("ETag");
            if (respEtag != null && !respEtag.trim().isEmpty()) {
                respEtag = respEtag.trim();
                if (etag != null && !etag.isEmpty() && !etag.equals(respEtag)) {
                    throw new FatalHttpException("电脑上的视频文件已变更，请重新打开");
                }
                etag = respEtag;
            }
            length = parseLongStrict(range.group(3), "电脑返回的视频范围无效");
            cursor = offset;
            input = new BufferedInputStream(conn.getInputStream(), 131072);
        }

        private boolean skipForward(long gap) throws IOException {
            if (input == null || gap <= 0 || gap > MAX_FORWARD_SKIP) return false;
            long remaining = gap;
            while (remaining > 0) {
                if (cancelled) throw new FatalHttpException("已取消读取");
                int n = input.read(skipScratch, 0, (int) Math.min(remaining, skipScratch.length));
                if (n < 0) return false;
                remaining -= n;
                cursor += n;
            }
            return true;
        }

        private int readFromCache(long offset, int want, byte[] data) {
            if (want <= 0 || cache.isEmpty()) return -1;
            Iterator<CachedChunk> it = cache.iterator();
            while (it.hasNext()) {
                CachedChunk chunk = it.next();
                if (offset >= chunk.start && offset + want <= chunk.start + chunk.bytes.length) {
                    System.arraycopy(chunk.bytes, (int) (offset - chunk.start), data, 0, want);
                    it.remove();
                    cache.addFirst(chunk);
                    return want;
                }
            }
            return -1;
        }

        private void rememberChunk(long offset, byte[] data, int len) {
            if (len <= 0 || len > CACHE_MAX_BYTES) return;
            Iterator<CachedChunk> it = cache.iterator();
            while (it.hasNext()) {
                CachedChunk c = it.next();
                if (c.start == offset && c.bytes.length <= len) {
                    it.remove();
                    break;
                }
            }
            cache.addFirst(new CachedChunk(offset, Arrays.copyOf(data, len)));
            while (cache.size() > CACHE_MAX_ENTRIES) {
                cache.removeLast();
            }
        }

        private void sleepRetry(long ms) throws IOException {
            try {
                Thread.sleep(ms);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                throw new FatalHttpException("已取消读取");
            }
            if (cancelled) throw new FatalHttpException("已取消读取");
        }

        long getSize() throws IOException {
            if (length >= 0) return Math.max(0, length);
            IOException lastError = null;
            for (int attempt = 0; attempt <= RETRY_BACKOFF_MS.length; attempt++) {
                try {
                    if (probeHead()) {
                        return Math.max(0, length);
                    }
                    open(0);
                    return Math.max(0, length);
                } catch (FatalHttpException e) {
                    throw e;
                } catch (IOException e) {
                    lastError = e;
                    closeStream();
                    if (cancelled || attempt == RETRY_BACKOFF_MS.length) throw e;
                    sleepRetry(RETRY_BACKOFF_MS[attempt]);
                }
            }
            throw lastError != null ? lastError : new IOException("无法获取视频大小");
        }

        int read(long offset, int size, byte[] data) throws IOException {
            if (cancelled || size <= 0) return 0;
            if (length >= 0 && offset >= length) return 0;
            if (length >= 0) {
                int clamped = (int) Math.min(size, length - offset);
                int cached = readFromCache(offset, clamped, data);
                if (cached >= 0) return cached;
            }
            int total = 0;
            IOException lastError = null;
            for (int attempt = 0; attempt <= RETRY_BACKOFF_MS.length; attempt++) {
                try {
                    long curOffset = offset + total;
                    if (input == null || cursor != curOffset) {
                        long gap = curOffset - cursor;
                        if (!(input != null && gap > 0 && gap <= MAX_FORWARD_SKIP && skipForward(gap))) {
                            open(curOffset);
                        }
                    }
                    if (length >= 0 && curOffset >= length) return total;
                    if (input == null) return total;
                    int want = (int) Math.min(size, length - offset);
                    while (total < want) {
                        if (cancelled) return total;
                        int n = input.read(data, total, want - total);
                        if (n < 0) throw new EOFException("连接提前中断，请检查电脑共享");
                        total += n;
                        cursor += n;
                    }
                    rememberChunk(offset, data, total);
                    return total;
                } catch (FatalHttpException e) {
                    throw e;
                } catch (IOException e) {
                    lastError = e;
                    closeStream();
                    if (cancelled || attempt == RETRY_BACKOFF_MS.length) throw e;
                    sleepRetry(RETRY_BACKOFF_MS[attempt]);
                }
            }
            throw lastError != null ? lastError : new IOException("视频读取失败");
        }
    }
}
