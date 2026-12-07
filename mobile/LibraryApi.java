package cn.xueji.mobile;

import org.json.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import android.os.*;

final class LibraryApi {
    interface Result {void accept(Object value) throws Exception;}
    private final ExecutorService queue=Executors.newSingleThreadExecutor();
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final URL endpoint;
    private final String cookie;
    LibraryApi(String video,String cookie) throws IOException {
        endpoint=new URL(new URL(video),"/library");
        this.cookie=cookie;
    }
    static JSONObject args(Object... pairs){
        JSONObject data=new JSONObject();
        try{for(int i=0;i<pairs.length;i+=2)data.put((String)pairs[i],pairs[i+1]);}
        catch(JSONException e){throw new IllegalArgumentException(e);}
        return data;
    }
    void send(JSONObject data,Result done,java.util.function.Consumer<String> error){
        queue.execute(()->{
            HttpURLConnection c=null;
            try{
                c=(HttpURLConnection)endpoint.openConnection();
                c.setInstanceFollowRedirects(false);c.setConnectTimeout(5000);c.setReadTimeout(12000);
                c.setRequestMethod("POST");c.setDoOutput(true);
                c.setRequestProperty("Content-Type","application/json");c.setRequestProperty("X-XueJi","catalog");c.setRequestProperty("Cookie",cookie);
                try(OutputStream out=c.getOutputStream()){out.write(data.toString().getBytes(StandardCharsets.UTF_8));}
                int code=c.getResponseCode();
                if(code!=200)throw new IOException(code==403?"请重新配对":"电脑未能保存或读取资料，请检查共享端版本（"+code+"）");
                StringBuilder buf=new StringBuilder();
                try(BufferedReader r=new BufferedReader(new InputStreamReader(c.getInputStream(),StandardCharsets.UTF_8))){
                    String line;while((line=r.readLine())!=null)buf.append(line);
                }
                Object value=new JSONTokener(buf.toString()).nextValue();
                if(done!=null)ui.post(()->{try{done.accept(value);}catch(Exception e){error.accept(e.toString());}});
            }catch(Exception e){ui.post(()->error.accept(e.getMessage()));}
            finally{if(c!=null)c.disconnect();}
        });
    }
    void close(){queue.shutdown();}
}
