package cn.xueji.mobile;

import android.app.*;
import android.os.*;
import android.net.Uri;
import android.content.Intent;
import android.graphics.Color;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.nio.charset.StandardCharsets;

public class Main extends Activity {
    private LinearLayout screen;
    private WebView web;
    private String origin;
    private View full;
    private WebChromeClient.CustomViewCallback callback;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        screen = new LinearLayout(this);
        screen.setOrientation(LinearLayout.VERTICAL);
        screen.setOnApplyWindowInsetsListener((v,insets)->{
            v.setPadding(0,insets.getSystemWindowInsetTop(),0,insets.getSystemWindowInsetBottom());
            return insets;
        });
        setContentView(screen);
        Uri link = getIntent().getData();
        String address = link == null ? null : link.getQueryParameter("addr");
        String pin = link == null ? null : link.getQueryParameter("pin");
        connectForm(address, pin);
    }
    private void button(LinearLayout parent,String label,Runnable action) {
        Button b = new Button(this);
        b.setText(label);
        b.setOnClickListener(v -> action.run());
        parent.addView(b);
    }
    private void connectForm(String suggested,String pin) {
        screen.removeAllViews();
        if (web != null) { web.destroy(); web=null; }
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        int pad=(int)(24*getResources().getDisplayMetrics().density);
        form.setPadding(pad,pad,pad,pad);
        screen.addView(form);
        TextView title=new TextView(this);
        title.setText("连接学迹视频库");
        title.setTextSize(25);
        form.addView(title);
        TextView help=new TextView(this);
        help.setText("在电脑上开启「安卓连接」，输入窗口中显示的地址。");
        form.addView(help);
        EditText addr=new EditText(this);
        addr.setSingleLine();
        addr.setHint("192.168.1.10:端口");
        addr.setText(suggested==null?getPreferences(0).getString("address",""):suggested);
        form.addView(addr);
        button(form,"连接电脑",()->connect(addr.getText().toString().trim(),pin));
        button(form,"查看手机已下载的视频",()->startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)));
    }
    private void connect(String address,String pin) {
        if (!address.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}:[0-9]{1,5}")) {
            toast("请输入电脑窗口显示的 IP 地址和端口"); return;
        }
        String[] halves=address.split(":");
        String[] parts=halves[0].split("\\.");
        int a=Integer.parseInt(parts[0]), b=Integer.parseInt(parts[1]);
        int port=Integer.parseInt(halves[1]);
        if (!(a==10 || a==192 && b==168 || a==172 && b>=16 && b<=31 || a==169 && b==254)
            || b>255 || Integer.parseInt(parts[2])>255 || Integer.parseInt(parts[3])>255 || port<1 || port>65535) {
            toast("请使用电脑的局域网地址"); return;
        }
        origin="http://"+address;
        getPreferences(0).edit().putString("address",address).apply();
        screen.removeAllViews();
        button(screen,"更换电脑",()->connectForm(null,null));
        web=new WebView(this);
        screen.addView(web,new LinearLayout.LayoutParams(-1,0,1));
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowContentAccess(false);
        web.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView w,WebResourceRequest req){
                Uri uri=req.getUrl();
                if (!origin.equals(uri.getScheme()+"://"+uri.getAuthority())) return true;
                if (req.isForMainFrame() && uri.getPath()!=null && uri.getPath().matches("/play/[0-9]+")){
                    Intent player=new Intent(Main.this,Player.class);
                    player.putExtra("url",origin+uri.getPath().replace("/play/","/video/"));
                    player.putExtra("cookie",CookieManager.getInstance().getCookie(origin));
                    player.putExtra("queue",uri.getQueryParameter("queue"));
                    startActivityForResult(player,4);
                    return true;
                }
                if (uri.getPath()!=null && uri.getPath().matches("/download/[0-9]+")){
                    download(uri); return true;
                }
                return false;
            }
            @Override public void onReceivedError(WebView w,WebResourceRequest req,WebResourceError error){
                if(req.isForMainFrame()) toast("无法连接，请检查电脑共享、Wi-Fi 和防火墙。");
            }
        });
        web.setWebChromeClient(new WebChromeClient(){
            @Override public void onShowCustomView(View view,CustomViewCallback cb){
                if(full!=null){cb.onCustomViewHidden();return;}
                full=view;callback=cb;
                ((ViewGroup)getWindow().getDecorView()).addView(view,new ViewGroup.LayoutParams(-1,-1));
                view.setBackgroundColor(Color.BLACK);
            }
            @Override public void onHideCustomView(){exitFull();}
        });
        if(pin!=null && pin.matches("[0-9]{8}"))
            web.postUrl(origin+"/pair",("pin="+pin).getBytes(StandardCharsets.US_ASCII));
        else web.loadUrl(origin+"/");
    }
    private void download(Uri link){
        String name=link.getQueryParameter("name");
        if(name==null || name.isEmpty()) name="视频.mp4";
        name=name.replaceAll("[^\\p{L}\\p{N} ._()-]","_");
        Uri video=Uri.parse(origin+link.getPath().replace("/download/","/video/"));
        try {
            DownloadManager.Request request=new DownloadManager.Request(video);
            request.addRequestHeader("Cookie",CookieManager.getInstance().getCookie(origin));
            request.setTitle(name);
            request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS,System.currentTimeMillis()+"-"+name);
            request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            ((DownloadManager)getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            toast("正在保存到手机下载目录");
        }catch(RuntimeException e){toast("无法开始下载，请检查手机存储和下载管理器。");}
    }
    private void exitFull(){
        if(full==null)return;
        ((ViewGroup)full.getParent()).removeView(full);
        full=null;callback.onCustomViewHidden();
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);
        if(request==4 && result==RESULT_OK && data!=null && web!=null){
            String id=data.getStringExtra("details");
            if(id!=null && id.matches("[0-9]+")) web.loadUrl(origin+"/play/"+id);
        }
        else if(request==4 && web!=null)web.evaluateJavascript("window.refreshLibrary && refreshLibrary()",null);
    }
    private void toast(String s){Toast.makeText(this,s,Toast.LENGTH_LONG).show();}
    @Override public void onBackPressed(){
        if(full!=null)exitFull();
        else if(web!=null && web.canGoBack())web.goBack();
        else if(web!=null)connectForm(null,null);
        else super.onBackPressed();
    }
}
