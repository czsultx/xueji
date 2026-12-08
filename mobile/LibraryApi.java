package cn.xueji.mobile;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.function.Consumer;

final class LibraryApi {
    interface Result {
        void accept(Object value) throws Exception;
    }

    private final ExecutorService queue = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final URL endpoint;
    private final String cookie;
    private volatile boolean closed;

    LibraryApi(String video, String cookie) throws IOException {
        this.endpoint = new URL(new URL(video), "/library");
        this.cookie = cookie;
    }

    static JSONObject args(Object... pairs) {
        JSONObject data = new JSONObject();
        try {
            for (int i = 0; i < pairs.length; i += 2) {
                data.put((String) pairs[i], pairs[i + 1]);
            }
        } catch (JSONException e) {
            throw new IllegalArgumentException(e);
        }
        return data;
    }

    private static String readAll(InputStream stream) throws IOException {
        if (stream == null) return "";
        StringBuilder buf = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                buf.append(line);
            }
        }
        return buf.toString();
    }

    private static String extractError(HttpURLConnection conn, int code) {
        if (code == 403) return "请重新配对";
        try {
            String raw = readAll(conn.getErrorStream());
            if (!raw.isEmpty()) {
                Object parsed = new JSONTokener(raw).nextValue();
                if (parsed instanceof JSONObject) {
                    String msg = ((JSONObject) parsed).optString("error");
                    if (!msg.isEmpty()) return msg;
                }
            }
        } catch (Exception ignored) {
        }
        return "电脑未能保存或读取资料（HTTP " + code + "）";
    }

    private static String friendlyException(Exception e) {
        if (e instanceof SocketTimeoutException) return "连接电脑超时，请检查局域网";
        if (e instanceof ConnectException) return "无法连接电脑共享服务";
        String msg = e.getMessage();
        return (msg != null && !msg.isEmpty()) ? msg : e.getClass().getSimpleName();
    }

    void send(JSONObject data, Result done, Consumer<String> error) {
        if (closed) return;
        try {
            queue.execute(() -> {
                if (closed) return;
                HttpURLConnection c = null;
                try {
                    c = (HttpURLConnection) endpoint.openConnection();
                    c.setInstanceFollowRedirects(false);
                    c.setConnectTimeout(5000);
                    c.setReadTimeout(12000);
                    c.setRequestMethod("POST");
                    c.setDoOutput(true);
                    c.setRequestProperty("Content-Type", "application/json");
                    c.setRequestProperty("X-XueJi", "catalog");
                    c.setRequestProperty("Cookie", cookie);
                    try (OutputStream out = c.getOutputStream()) {
                        out.write(data.toString().getBytes(StandardCharsets.UTF_8));
                    }
                    int code = c.getResponseCode();
                    if (code != 200) {
                        throw new IOException(extractError(c, code));
                    }
                    String body = readAll(c.getInputStream());
                    Object value = new JSONTokener(body).nextValue();
                    if (done != null && !closed) {
                        ui.post(() -> {
                            if (closed) return;
                            try {
                                done.accept(value);
                            } catch (Exception e) {
                                if (error != null) error.accept(friendlyException(e));
                            }
                        });
                    }
                } catch (Exception e) {
                    if (!closed && error != null) {
                        String msg = friendlyException(e);
                        ui.post(() -> {
                            if (!closed) error.accept(msg);
                        });
                    }
                } finally {
                    if (c != null) c.disconnect();
                }
            });
        } catch (RejectedExecutionException ignored) {
        }
    }

    void close() {
        closed = true;
        queue.shutdownNow();
    }
}
