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
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** A seekable, cancellable read-only descriptor backed by the paired PC's HTTP range endpoint. */
final class LibraryFile extends ProxyFileDescriptorCallback {
    private static final Pattern CONTENT_RANGE = Pattern.compile("bytes ([0-9]+)-([0-9]+)/([0-9]+)");
    private static final long MAX_FORWARD_SKIP = 64 * 1024;

    private final URL url;
    private final String cookie;
    private final byte[] skipScratch = new byte[8192];

    private volatile HttpURLConnection connection;
    private volatile boolean cancelled;
    private InputStream input;
    private long cursor;
    private long length = -1;
    volatile String problem;

    LibraryFile(URL url, String cookie) {
        this.url = url;
        this.cookie = cookie;
    }

    /** Abort any active HTTP stream so LibVLC teardown never stalls waiting on socket read timeout. */
    void cancel() {
        cancelled = true;
        HttpURLConnection active = connection;
        if (active != null) {
            try {
                active.disconnect();
            } catch (Exception ignored) {
            }
        }
    }

    private void closeStream() {
        HttpURLConnection active = connection;
        connection = null;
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

    private void open(long offset) throws IOException {
        if (cancelled) throw new IOException("已取消读取");
        closeStream();
        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
        connection = conn;
        conn.setInstanceFollowRedirects(false);
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(15000);
        conn.setRequestProperty("Cookie", cookie);
        conn.setRequestProperty("Accept-Encoding", "identity");
        conn.setRequestProperty("Range", "bytes=" + offset + "-");
        int status = conn.getResponseCode();
        if (status == 416) {
            String cr = conn.getHeaderField("Content-Range");
            if (cr != null && cr.startsWith("bytes */")) {
                long total = Long.parseLong(cr.substring(8).trim());
                length = total;
                cursor = offset;
                closeStream();
                return;
            }
        }
        if (status != 206) {
            throw new IOException(
                    status == 401 ? "配对已过期，请返回重新连接电脑"
                            : status == 404 ? "电脑上的视频已移动或磁盘未连接"
                            : "电脑读取失败（HTTP " + status + "）");
        }
        String header = conn.getHeaderField("Content-Range");
        Matcher range = CONTENT_RANGE.matcher(header == null ? "" : header);
        if (!range.matches() || Long.parseLong(range.group(1)) != offset) {
            throw new IOException("电脑返回的视频范围无效");
        }
        length = Long.parseLong(range.group(3));
        cursor = offset;
        input = new BufferedInputStream(conn.getInputStream(), 131072);
    }

    private boolean skipForward(long gap) throws IOException {
        if (input == null || gap <= 0 || gap > MAX_FORWARD_SKIP) return false;
        long remaining = gap;
        while (remaining > 0) {
            if (cancelled) throw new IOException("已取消读取");
            int n = input.read(skipScratch, 0, (int) Math.min(remaining, skipScratch.length));
            if (n < 0) return false;
            remaining -= n;
            cursor += n;
        }
        return true;
    }

    private ErrnoException fail(IOException e) {
        if (!cancelled) {
            problem = e.getMessage();
        }
        closeStream();
        return new ErrnoException("read", OsConstants.EIO, e);
    }

    @Override
    public long onGetSize() throws ErrnoException {
        try {
            if (length < 0) open(0);
            return Math.max(0, length);
        } catch (IOException e) {
            throw fail(e);
        }
    }

    @Override
    public int onRead(long offset, int size, byte[] data) throws ErrnoException {
        if (cancelled) return 0;
        if (length >= 0 && offset >= length) return 0;
        try {
            if (input == null || cursor != offset) {
                long gap = offset - cursor;
                if (!(input != null && gap > 0 && gap <= MAX_FORWARD_SKIP && skipForward(gap))) {
                    open(offset);
                }
            }
            if (length >= 0 && offset >= length) return 0;
            if (input == null) return 0;
            int want = (int) Math.min(size, length - offset);
            int total = 0;
            while (total < want) {
                if (cancelled) return total;
                int n = input.read(data, total, want - total);
                if (n < 0) throw new EOFException("连接提前中断，请检查电脑共享");
                total += n;
            }
            cursor += total;
            return total;
        } catch (IOException e) {
            throw fail(e);
        }
    }

    @Override
    public void onRelease() {
        cancel();
        closeStream();
        Looper looper = Looper.myLooper();
        if (looper != null) {
            looper.quitSafely();
        }
    }
}
