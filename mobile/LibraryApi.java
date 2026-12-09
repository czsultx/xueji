package cn.xueji.mobile;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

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

    private final ExecutorService queue = Executors.newFixedThreadPool(2);
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final URL baseUrl;
    private final URL endpoint;
    private final String cookie;
    private volatile boolean uiClosed;

    LibraryApi(String video, String cookie) throws IOException {
        this.baseUrl = new URL(video);
        this.endpoint = new URL(this.baseUrl, "/library");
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
        char[] chunk = new char[4096];
        try (InputStreamReader reader = new InputStreamReader(stream, StandardCharsets.UTF_8)) {
            int n;
            while ((n = reader.read(chunk)) >= 0) {
                buf.append(chunk, 0, n);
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

    private String postJson(JSONObject data, int connectMs, int readMs) throws IOException {
        HttpURLConnection c = null;
        try {
            byte[] payload = data.toString().getBytes(StandardCharsets.UTF_8);
            c = (HttpURLConnection) endpoint.openConnection();
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout(connectMs);
            c.setReadTimeout(readMs);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(payload.length);
            c.setRequestProperty("Content-Type", "application/json");
            c.setRequestProperty("X-XueJi", "catalog");
            c.setRequestProperty("Cookie", cookie);
            try (OutputStream out = c.getOutputStream()) {
                out.write(payload);
            }
            int code = c.getResponseCode();
            if (code != 200) {
                throw new IOException(extractError(c, code));
            }
            return readAll(c.getInputStream());
        } finally {
            if (c != null) c.disconnect();
        }
    }

    void send(JSONObject data, Result done, Consumer<String> error) {
        if (uiClosed) return;
        try {
            queue.execute(() -> {
                if (uiClosed) return;
                try {
                    String body = postJson(data, 5000, 12000);
                    Object value = new JSONTokener(body).nextValue();
                    if (done != null && !uiClosed) {
                        ui.post(() -> {
                            if (uiClosed) return;
                            try {
                                done.accept(value);
                            } catch (Exception e) {
                                if (error != null) error.accept(friendlyException(e));
                            }
                        });
                    }
                } catch (Exception e) {
                    if (!uiClosed && error != null) {
                        String msg = friendlyException(e);
                        ui.post(() -> {
                            if (!uiClosed) error.accept(msg);
                        });
                    }
                }
            });
        } catch (RejectedExecutionException ignored) {
        }
    }

    /** Send a best-effort state save (such as exit progress) that can finish even after close() starts shutting down. */
    void sendFireAndForget(JSONObject data) {
        try {
            queue.execute(() -> {
                try {
                    postJson(data, 3000, 4000);
                } catch (Exception ignored) {
                }
            });
        } catch (RejectedExecutionException ignored) {
        }
    }

    /** Perform an authenticated GET returning JSON (used for incremental subtitle polling). */
    void getJson(String relativePath, Result done, Consumer<String> error) {
        if (uiClosed) return;
        try {
            queue.execute(() -> {
                if (uiClosed) return;
                HttpURLConnection c = null;
                try {
                    URL target = new URL(baseUrl, relativePath);
                    c = (HttpURLConnection) target.openConnection();
                    c.setInstanceFollowRedirects(false);
                    c.setConnectTimeout(4000);
                    c.setReadTimeout(8000);
                    c.setRequestMethod("GET");
                    c.setRequestProperty("Cookie", cookie);
                    int code = c.getResponseCode();
                    if (code != 200) {
                        throw new IOException(extractError(c, code));
                    }
                    String body = readAll(c.getInputStream());
                    Object value = new JSONTokener(body).nextValue();
                    if (done != null && !uiClosed) {
                        ui.post(() -> {
                            if (uiClosed) return;
                            try {
                                done.accept(value);
                            } catch (Exception e) {
                                if (error != null) error.accept(friendlyException(e));
                            }
                        });
                    }
                } catch (Exception e) {
                    if (!uiClosed && error != null) {
                        String msg = friendlyException(e);
                        ui.post(() -> {
                            if (!uiClosed) error.accept(msg);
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
        uiClosed = true;
        queue.shutdown();
    }
}
