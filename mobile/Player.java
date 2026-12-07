package cn.xueji.mobile;

import android.app.*;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.graphics.Color;
import android.net.Uri;
import android.os.*;
import android.os.storage.StorageManager;
import android.view.*;
import android.widget.*;
import java.net.URL;
import java.util.Locale;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import org.json.*;
import java.io.ByteArrayOutputStream;
import org.videolan.libvlc.*;

public class Player extends Activity {
    private final Handler ui=new Handler(Looper.getMainLooper());
    private LibVLC engine;
    private MediaPlayer player;
    private ParcelFileDescriptor descriptor;
    private LibraryFile file;
    private FrameLayout stage;
    private TextureView picture;
    private LinearLayout controls;
    private TextView status,clock;
    private Button play;
    private SeekBar seek;
    private boolean dragging,holding,hardware,ended,foreground;
    private float speed=1,zoom=1;
    private double aspect=16.0/9;
    private long restore;
    private LibraryApi api;
    private JSONObject info;
    private JSONArray playlist=new JSONArray();
    private LinearLayout top;
    private TextView title;
    private Button heart;
    private long id,lastSave,videoGeneration;
    private boolean adjusting;
    private float startBrightness;
    private int startVolume;
    private android.media.AudioManager audio;
    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private void notice(String text){if(!isDestroyed()&&!isFinishing())Toast.makeText(this,text,Toast.LENGTH_SHORT).show();}
    private void sync(String op,LibraryApi.Result result,Object... extras){
        if(api==null)return;
        JSONObject data=LibraryApi.args(extras);
        long generation=videoGeneration;
        try{data.put("op",op);data.put("id",id);}catch(JSONException e){throw new IllegalArgumentException(e);}
        api.send(data,v->{if(generation==videoGeneration&&!isDestroyed()&&result!=null)result.accept(v);},this::notice);
    }
    private void updateInfo(Object value){
        info=(JSONObject)value;title.setText(info.optString("name"));
        heart.setText("♥ "+info.optLong("favorite"));
        heart.setTextColor(info.optLong("favorite")>0?0xffff929f:Color.WHITE);
    }
    private void savePosition(){
        if(info==null||player==null||restore>0||player.getLength()<=0||player.getTime()<0)return;
        sync("progress",null,"stamp",info.optJSONArray("stamp"),"position",player.getTime()/1000.0,"duration",player.getLength()/1000.0);
        lastSave=SystemClock.elapsedRealtime();
    }
    private void loadInfo(long position){
        sync("open",v->{
            updateInfo(v);JSONObject progress=info.optJSONObject("progress");
            if(position==0 && progress!=null){
                double seconds=progress.optDouble("position",0);
                if(seconds>0 && seconds<progress.optDouble("duration",0)-2){
                    restore=(long)(seconds*1000);
                    if(player!=null&&player.isSeekable()){player.setTime(restore);restore=0;}
                }
            }
        });
    }
    private void setChrome(boolean visible){
        int mode=visible?View.VISIBLE:View.GONE;controls.setVisibility(mode);top.setVisibility(mode);
        ui.removeCallbacks(hideChrome);if(visible)ui.postDelayed(hideChrome,4500);
    }
    private final Runnable hideChrome=()->{if(player!=null&&player.isPlaying()&&!dragging)setChrome(false);};
    private final Runnable tick=new Runnable(){
        public void run(){
            if(player==null)return;
            long duration=Math.max(0,player.getLength()),pos=Math.max(0,player.getTime());
            if(!dragging){
                seek.setProgress(duration==0?0:(int)(10000L*pos/duration));
                clock.setText(time(pos)+" / "+time(duration));
            }
            seek.setEnabled(duration>0 && player.isSeekable());
            if(player.isPlaying() && SystemClock.elapsedRealtime()-lastSave>15000)savePosition();
            play.setText(ended?"重播":player.isPlaying()?"暂停":"播放");
            ui.postDelayed(this,400);
        }
    };
    private static String time(long ms){
        long s=ms/1000;
        return s>=3600?String.format(Locale.ROOT,"%d:%02d:%02d",s/3600,s/60%60,s%60):
                String.format(Locale.ROOT,"%02d:%02d",s/60,s%60);
    }
    private Button action(LinearLayout row,String label,Runnable tap){
        Button b=new Button(this);
        b.setBackgroundColor(Color.TRANSPARENT);b.setTextColor(Color.WHITE);b.setAllCaps(false);
        b.setText(label); b.setTextSize(14); b.setMinWidth(0); b.setMinimumWidth(0);
        b.setOnClickListener(v->tap.run());
        row.addView(b,new LinearLayout.LayoutParams(0,-2,1));
        return b;
    }
    private TextView label(){
        TextView t=new TextView(this);
        t.setTextColor(Color.WHITE);t.setGravity(Gravity.CENTER);return t;
    }
    @Override public void onCreate(Bundle state){
        super.onCreate(state);
        audio=(android.media.AudioManager)getSystemService(AUDIO_SERVICE);
        setVolumeControlStream(android.media.AudioManager.STREAM_MUSIC);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN|View.SYSTEM_UI_FLAG_HIDE_NAVIGATION|View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        LinearLayout root=new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);root.setBackgroundColor(Color.BLACK);
        setContentView(root);
        stage=new FrameLayout(this);
        root.addView(stage,new LinearLayout.LayoutParams(-1,0,1));
        picture=new TextureView(this);
        stage.addView(picture,new FrameLayout.LayoutParams(-1,-1,Gravity.CENTER));
        stage.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob)->resize());
        status=label();status.setBackgroundColor(0x85000000);
        stage.addView(status,new FrameLayout.LayoutParams(-2,-2,Gravity.CENTER));
        top=new LinearLayout(this);top.setGravity(Gravity.CENTER_VERTICAL);
        top.setBackground(new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,new int[]{0xdd071416,0x10071416}));
        stage.addView(top,new FrameLayout.LayoutParams(-1,dp(62),Gravity.TOP));
        Button back=action(top,"‹",this::finish);back.setTextSize(28);back.setContentDescription("返回资料库");
        back.setLayoutParams(new LinearLayout.LayoutParams(dp(50),-1));
        title=label();title.setSingleLine();title.setEllipsize(android.text.TextUtils.TruncateAt.END);
        title.setGravity(Gravity.START|Gravity.CENTER_VERTICAL);title.setTextSize(17);
        top.addView(title,new LinearLayout.LayoutParams(0,-1,1));
        heart=action(top,"♥",()->sync("like",this::updateInfo));
        heart.setContentDescription("增加喜欢次数，长按自定义次数");
        heart.setLayoutParams(new LinearLayout.LayoutParams(-2,-1));
        heart.setOnLongClickListener(v->{editValue("喜欢次数（0 为不喜欢）",info==null?"0":info.optString("favorite"),s->{
            try{sync("count",this::updateInfo,"value",Long.parseLong(s));}catch(NumberFormatException e){notice("请输入整数");}
        });return true;});
        controls=new LinearLayout(this);controls.setOrientation(LinearLayout.VERTICAL);
        controls.setPadding(dp(12),dp(12),dp(12),dp(7));
        controls.setBackground(new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,new int[]{0x16081719,0xee081719,0xfa081719}));
        stage.addView(controls,new FrameLayout.LayoutParams(-1,-2,Gravity.BOTTOM));
        clock=label();controls.addView(clock);
        seek=new SeekBar(this);seek.setMax(10000);controls.addView(seek);
        seek.setProgressTintList(android.content.res.ColorStateList.valueOf(0xff65dec1));
        seek.setThumbTintList(android.content.res.ColorStateList.valueOf(0xff65dec1));
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onStartTrackingTouch(SeekBar s){dragging=true;}
            public void onProgressChanged(SeekBar s,int value,boolean user){
                if(user && player!=null)clock.setText(time(player.getLength()*value/10000)+" / "+time(player.getLength()));
            }
            public void onStopTrackingTouch(SeekBar s){
                if(player!=null && player.isSeekable())player.setTime(player.getLength()*s.getProgress()/10000);
                dragging=false;setChrome(true);
            }
        });
        LinearLayout row=new LinearLayout(this);controls.addView(row);
        action(row,"−10 秒",()->jump(-10000));
        play=action(row,"播放",()->{
            if(player==null || ended){open(0);return;}
            if(player.isPlaying())player.pause();else player.play();
        });
        GradientDrawable pill=new GradientDrawable();pill.setColor(0xffa1ead9);pill.setCornerRadius(dp(24));
        play.setBackground(pill);play.setTextColor(0xff103a32);play.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        action(row,"+10 秒",()->jump(10000));
        action(row,"选集",this::showPlaylist);
        action(row,"更多",this::menu);
        GestureDetector gestures=new GestureDetector(this,new GestureDetector.SimpleOnGestureListener(){
            public boolean onDown(android.view.MotionEvent e){
                adjusting=false;
                startBrightness=getWindow().getAttributes().screenBrightness;
                if(startBrightness<0)startBrightness=android.provider.Settings.System.getInt(getContentResolver(),android.provider.Settings.System.SCREEN_BRIGHTNESS,127)/255f;
                startVolume=audio.getStreamVolume(android.media.AudioManager.STREAM_MUSIC);
                return true;
            }
            public boolean onScroll(MotionEvent a,MotionEvent b,float dx,float dy){
                if(a==null||b.getPointerCount()!=1||holding)return false;
                float delta=a.getY()-b.getY();
                if(!adjusting&&(Math.abs(delta)<dp(24)||Math.abs(delta)<1.5f*Math.abs(b.getX()-a.getX())))return false;
                adjusting=true;float change=delta/Math.max(1,stage.getHeight())*1.4f;
                if(a.getX()<stage.getWidth()/2f){
                    WindowManager.LayoutParams params=getWindow().getAttributes();
                    params.screenBrightness=Math.min(1f,Math.max(.03f,startBrightness+change));getWindow().setAttributes(params);
                    status.setText("亮度  "+Math.round(params.screenBrightness*100)+"%");
                }else{
                    int stream=android.media.AudioManager.STREAM_MUSIC,max=audio.getStreamMaxVolume(stream);
                    int level=Math.min(max,Math.max(0,startVolume+Math.round(change*max)));
                    audio.setStreamVolume(stream,level,0);status.setText("音量  "+Math.round(level*100f/Math.max(max,1))+"%");
                }
                return true;
            }
            public boolean onSingleTapConfirmed(MotionEvent e){
                setChrome(controls.getVisibility()!=View.VISIBLE);return true;
            }
            public boolean onDoubleTap(MotionEvent e){jump(e.getX()<stage.getWidth()/2f?-10000:10000);return true;}
            public void onLongPress(MotionEvent e){
                if(player!=null && player.isPlaying()){
                    holding=true;player.setRate(2);status.setText("2×  ·  松手恢复");
                }
            }
        });
        ScaleGestureDetector pinch=new ScaleGestureDetector(this,new ScaleGestureDetector.SimpleOnScaleGestureListener(){
            public boolean onScale(ScaleGestureDetector g){
                zoom=Math.max(1,Math.min(3,zoom*g.getScaleFactor()));resize();return true;
            }
        });
        stage.setOnTouchListener((v,e)->{
            pinch.onTouchEvent(e);
            if(!pinch.isInProgress())gestures.onTouchEvent(e);
            if(e.getActionMasked()==MotionEvent.ACTION_UP || e.getActionMasked()==MotionEvent.ACTION_CANCEL || e.getPointerCount()>1)releaseHold();
            if(adjusting && (e.getActionMasked()==MotionEvent.ACTION_UP || e.getActionMasked()==MotionEvent.ACTION_CANCEL)){adjusting=false;status.setText("");}
            return true;
        });
        try{
            engine=new LibVLC(this);
            String url=getIntent().getStringExtra("url");
            id=Long.parseLong(Uri.parse(url).getLastPathSegment());
            try{
                api=new LibraryApi(url,getIntent().getStringExtra("cookie"));
                String filter=getIntent().getStringExtra("queue");
                if(filter!=null){JSONObject q=new JSONObject(filter);q.put("op","queue");api.send(q,v->playlist=(JSONArray)v,this::notice);}
            }catch(Exception e){notice("资料库连接失败");}
            long pos=state==null?0:state.getLong("position");
            open(pos);loadInfo(pos);setChrome(true);
        }catch(RuntimeException|LinkageError e){status.setText("解码引擎无法启动："+e.getClass().getSimpleName());}
    }
    private void open(long position){
        release();
        if(engine==null)return;
        status.setText("正在读取电脑上的视频…");
        try{
            String cookie=getIntent().getStringExtra("cookie");
            if(cookie==null || cookie.isEmpty())throw new IllegalStateException("请返回并重新配对");
            file=new LibraryFile(new URL(getIntent().getStringExtra("url")),cookie);
            HandlerThread worker=new HandlerThread("XueJi media reader");worker.start();
            try{
                descriptor=getSystemService(StorageManager.class).openProxyFileDescriptor(
                    ParcelFileDescriptor.MODE_READ_ONLY,file,new Handler(worker.getLooper()));
            }catch(Exception e){worker.quitSafely();throw e;}
            restore=position;ended=false;
            player=new MediaPlayer(engine);
            player.getVLCVout().setVideoView(picture);
            player.getVLCVout().attachViews((out,w,h,vw,vh,sn,sd)->{
                if(vw>0 && vh>0){aspect=vw*(sn>0 && sd>0?(double)sn/sd:1)/vh;resize();}
            });
            Media media=new Media(engine,descriptor.getFileDescriptor());
            media.setHWDecoderEnabled(hardware,false);
            player.setMedia(media);media.release();
            player.setEventListener(e->{
                if(player==null)return;
                switch(e.type){
                    case MediaPlayer.Event.Playing:
                        if(!foreground){player.pause();break;}
                        if(!holding)player.setRate(speed);
                        status.setText("");setChrome(true);break;
                    case MediaPlayer.Event.Paused: setChrome(true);savePosition();break;
                    case MediaPlayer.Event.SeekableChanged:
                    case MediaPlayer.Event.LengthChanged:
                        if(restore>0 && player.isSeekable() && player.getLength()>0){player.setTime(restore);restore=0;}break;
                    case MediaPlayer.Event.EndReached:ended=true;status.setText("播放完毕");setChrome(true);break;
                    case MediaPlayer.Event.EncounteredError:
                        ended=true;
                        status.setText(file.problem!=null?file.problem:"视频打开失败，可在「更多」切换解码后重试");
                        setChrome(true);break;
                }
            });
            player.play();ui.post(tick);
        }catch(Exception e){release();status.setText("无法打开视频："+e.getMessage());}
    }
    private void resize(){
        if(stage==null || stage.getWidth()==0 || stage.getHeight()==0 || picture==null)return;
        int w=(int)Math.round(Math.min(stage.getWidth(),stage.getHeight()*aspect)*zoom);
        int h=(int)Math.round(w/aspect);
        FrameLayout.LayoutParams params=(FrameLayout.LayoutParams)picture.getLayoutParams();
        if(params.width!=w || params.height!=h){params.width=w;params.height=h;picture.setLayoutParams(params);}
        if(player!=null)player.getVLCVout().setWindowSize(w,h);
    }
    private void jump(long delta){
        if(player!=null && player.isSeekable())player.setTime(Math.max(0,Math.min(player.getLength(),player.getTime()+delta)));
    }
    private void menu(){
        String[] items={"播放设置与下载","编辑视频标签","当前画面设为封面","片段标记","播放下一集"};
        new AlertDialog.Builder(this).setItems(items,(d,n)->{
            if(n==0)playSettings();
            if(n==1 && info!=null){
                JSONArray tags=info.optJSONArray("tags");
                StringBuilder val=new StringBuilder();
                for(int i=0;i<tags.length();i++){if(i>0)val.append("，");val.append(tags.optString(i));}
                editValue("标签（逗号分隔）",val.toString(),s->sync("tags",this::updateInfo,"tags",new JSONArray(java.util.Arrays.asList(s.split("[,，、]")))));
            }
            if(n==2)saveCover();
            if(n==3)markers();
            if(n==4){for(int i=0;i+1<playlist.length();i++)if(playlist.optJSONObject(i).optLong("id")==id){switchTo(i+1);return;}notice("已是最后一个视频");}
        }).show();
    }
    private void switchTo(int index){
        JSONObject next=playlist.optJSONObject(index);
        if(next==null || next.optLong("id")==id)return;
        savePosition();videoGeneration++;info=null;id=next.optLong("id");
        title.setText(next.optString("name"));heart.setText("♥");
        String url=getIntent().getStringExtra("url");getIntent().putExtra("url",url.substring(0,url.lastIndexOf('/')+1)+id);
        open(0);loadInfo(0);setChrome(true);
    }
    private void showPlaylist(){
        if(playlist.length()==0){notice("当前播放列表为空，请从新版资料库打开视频");return;}
        String[] names=new String[playlist.length()];int selected=-1;
        for(int i=0;i<names.length;i++){JSONObject entry=playlist.optJSONObject(i);names[i]=entry.optString("name");if(entry.optLong("id")==id)selected=i;}
        new AlertDialog.Builder(this).setTitle("播放列表").setSingleChoiceItems(names,selected,(d,i)->{d.dismiss();switchTo(i);}).show();
    }
    private void editValue(String name,String old,java.util.function.Consumer<String> commit){
        EditText input=new EditText(this);input.setText(old);input.selectAll();
        new AlertDialog.Builder(this).setTitle(name).setView(input).setNegativeButton("取消",null)
            .setPositiveButton("保存",(d,i)->commit.accept(input.getText().toString().trim())).show();
    }
    private void saveCover(){
        if(player==null||info==null||!picture.isAvailable()){notice("尚无可用画面");return;}
        if(player.isPlaying())player.pause();
        Bitmap frame=picture.getBitmap(256,Math.max(1,Math.min(512,(int)(256/aspect))));
        if(frame==null){notice("无法读取当前画面");return;}
        Bitmap cover=Bitmap.createBitmap(256,144,Bitmap.Config.ARGB_8888);Canvas c=new Canvas(cover);c.drawColor(Color.BLACK);
        float w=Math.min(256,144*(float)aspect),h=(float)(w/aspect);
        c.drawBitmap(frame,null,new RectF((256-w)/2,(144-h)/2,(256+w)/2,(144+h)/2),new Paint(Paint.FILTER_BITMAP_FLAG));
        ByteArrayOutputStream out=new ByteArrayOutputStream();cover.compress(Bitmap.CompressFormat.PNG,100,out);
        frame.recycle();cover.recycle();sync("cover",v->{updateInfo(v);notice("封面已同步到电脑");},"stamp",info.optJSONArray("stamp"),"png",android.util.Base64.encodeToString(out.toByteArray(),android.util.Base64.NO_WRAP));
    }
    private void markers(){
        if(info==null||player==null)return;
        JSONArray list=info.optJSONArray("markers");String[] names=new String[list.length()+1];names[0]="在当前位置添加标记";
        for(int i=0;i<list.length();i++){JSONObject m=list.optJSONObject(i);names[i+1]=time((long)(1000*m.optDouble("time")))+"   "+m.optString("title");}
        new AlertDialog.Builder(this).setTitle("片段标记").setItems(names,(d,i)->{
            if(i==0){double pos=player.getTime()/1000.0;editValue("标记名称","",s->sync("marker",this::updateInfo,"position",pos,"title",s));}
            else {JSONObject m=list.optJSONObject(i-1);new AlertDialog.Builder(this).setItems(new String[]{"跳到此处","删除标记"},(a,n)->{
                if(n==0)player.setTime((long)(1000*m.optDouble("time")));else sync("unmark",this::updateInfo,"marker",m);
            }).show();}
        }).show();
    }
    private void playSettings(){
        String[] choices={"播放速度（当前 "+speed+"×）","画面缩放（当前 "+Math.round(zoom*100)+"%）","横屏 / 竖屏",
                hardware?"切换软件解码":"切换硬件解码","视频详情与下载","返回文件夹"};
        new AlertDialog.Builder(this).setItems(choices,(d,i)->{
            if(i==0){
                float[] rates={0.5f,1,1.25f,1.5f,2,3};
                new AlertDialog.Builder(this).setTitle("播放速度").setItems(new String[]{"0.5×","1×","1.25×","1.5×","2×","3×"},(x,n)->{
                    speed=rates[n];if(player!=null)player.setRate(speed);
                }).show();
            }else if(i==1){
                new AlertDialog.Builder(this).setTitle("画面缩放").setItems(new String[]{"适应屏幕","放大 1.5×","放大 2×"},(x,n)->{zoom=new float[]{1,1.5f,2}[n];resize();}).show();
            }else if(i==2)setRequestedOrientation(stage.getResources().getConfiguration().orientation==2?ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT:ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
            else if(i==3){hardware=!hardware;open(player==null?0:Math.max(0,player.getTime()));}
            else {
                if(i==4)setResult(RESULT_OK,new Intent().putExtra("details",Uri.parse(getIntent().getStringExtra("url")).getLastPathSegment()));
                finish();
            }
        }).show();
    }
    private void releaseHold(){
        if(holding){holding=false;if(player!=null)player.setRate(speed);status.setText("");}
    }
    private void release(){
        ui.removeCallbacks(tick);releaseHold();
        if(player!=null){player.setEventListener(null);player.stop();player.getVLCVout().detachViews();player.release();player=null;}
        if(descriptor!=null){try{descriptor.close();}catch(java.io.IOException ignored){}descriptor=null;}
    }
    @Override protected void onResume(){super.onResume();foreground=true;}
    @Override protected void onPause(){foreground=false;releaseHold();savePosition();if(player!=null && player.isPlaying())player.pause();super.onPause();}
    @Override protected void onSaveInstanceState(Bundle b){super.onSaveInstanceState(b);if(player!=null)b.putLong("position",player.getTime());}
    @Override protected void onDestroy(){ui.removeCallbacks(hideChrome);release();if(engine!=null)engine.release();if(api!=null)api.close();super.onDestroy();}
}
