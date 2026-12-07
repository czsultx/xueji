package cn.xueji.mobile;

import android.os.ProxyFileDescriptorCallback;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.io.*;
import java.net.*;
import java.util.regex.*;

/** A seekable, read-only descriptor backed by the paired PC's range endpoint. */
final class LibraryFile extends ProxyFileDescriptorCallback {
    private final URL url;
    private final String cookie;
    private HttpURLConnection connection;
    private InputStream input;
    private long cursor, length=-1;
    volatile String problem;

    LibraryFile(URL url,String cookie){this.url=url;this.cookie=cookie;}

    private void closeStream(){
        if(connection!=null) connection.disconnect();
        if(input!=null) try{input.close();}catch(IOException ignored){}
        connection=null;
        input=null;
    }
    private void open(long offset) throws IOException {
        closeStream();
        connection=(HttpURLConnection)url.openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(8000);
        connection.setReadTimeout(15000);
        connection.setRequestProperty("Cookie",cookie);
        connection.setRequestProperty("Accept-Encoding","identity");
        connection.setRequestProperty("Range","bytes="+offset+"-");
        int status=connection.getResponseCode();
        if(status!=206) throw new IOException(status==401?"配对已过期，请返回重新连接电脑":status==404?"电脑上的视频已移动或磁盘未连接":"电脑读取失败（HTTP "+status+"）");
        String header=connection.getHeaderField("Content-Range");
        Matcher range=Pattern.compile("bytes ([0-9]+)-([0-9]+)/([0-9]+)").matcher(header==null?"":header);
        if(!range.matches() || Long.parseLong(range.group(1))!=offset) throw new IOException("电脑返回的视频范围无效");
        length=Long.parseLong(range.group(3));
        cursor=offset;
        input=new BufferedInputStream(connection.getInputStream(),131072);
    }
    private ErrnoException fail(IOException e){
        problem=e.getMessage();
        closeStream();
        return new ErrnoException("read",OsConstants.EIO,e);
    }
    @Override public long onGetSize() throws ErrnoException {
        try{if(length<0)open(0);return length;}catch(IOException e){throw fail(e);}
    }
    @Override public int onRead(long offset,int size,byte[] data) throws ErrnoException {
        if(length>=0 && offset>=length)return 0;
        try{
            if(input==null || cursor!=offset)open(offset);
            int want=(int)Math.min(size,length-offset), total=0;
            while(total<want){
                int n=input.read(data,total,want-total);
                if(n<0)throw new EOFException("连接提前中断，请检查电脑共享");
                total+=n;
            }
            cursor+=total;
            return total;
        }catch(IOException e){throw fail(e);}
    }
    @Override public void onRelease(){closeStream();android.os.Looper.myLooper().quitSafely();}
}
