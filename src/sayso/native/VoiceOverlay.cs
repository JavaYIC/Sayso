using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace Shenggao.Native
{
    internal class FloatForm : Form
    {
        private static readonly Bitmap BrandMark = LoadBrandMark();
        private static Bitmap LoadBrandMark() {
            using(var stream=typeof(FloatForm).Assembly.GetManifestResourceStream("brand.png"))
            using(var image=Image.FromStream(stream)) return new Bitmap(image);
        }
        internal Color Surface, Ink, Muted, ButtonFill, BorderColor;
        internal bool English;
        internal float ScaleUnit;
        internal int Px(float value) { return (int)Math.Round(value*ScaleUnit); }
        internal string L(string cn, string en) { return English ? en : cn; }
        internal FloatForm(bool english, bool dark, Screen screen)
        {
            English=english;
            Surface = ColorTranslator.FromHtml(dark ? "#222222" : "#fcfcfc");
            Ink = ColorTranslator.FromHtml(dark ? "#eeeeee" : "#202020");
            Muted = ColorTranslator.FromHtml(dark ? "#b4b4b4" : "#646464");
            ButtonFill = ColorTranslator.FromHtml(dark ? "#313131" : "#f0f0f0");
            BorderColor = ColorTranslator.FromHtml(dark ? "#484848" : "#d9d9d9");
            AutoScaleMode=AutoScaleMode.None;
            FormBorderStyle=FormBorderStyle.None;
            StartPosition=FormStartPosition.Manual;
            ShowInTaskbar=false; TopMost=true; DoubleBuffered=true;
            BackColor=Surface; ForeColor=Ink;
            Location=screen.WorkingArea.Location;
            uint x=96, y=96;
            var point = new Point(screen.Bounds.Left+1, screen.Bounds.Top+1);
            try { GetDpiForMonitor(MonitorFromPoint(point,2),0,out x,out y); }
            catch(EntryPointNotFoundException) { x=96; }
            ScaleUnit=x<72 || x>768 ? 1 : x/96f;
            Font=new Font("Microsoft YaHei UI", Px(14), FontStyle.Regular, GraphicsUnit.Pixel);
        }
        internal void PositionAt(Screen display, int w, int h, int margin, bool bottom=false)
        {
            Rectangle a=display.WorkingArea;
            int width=Math.Min(Px(w), a.Width), height=Math.Min(Px(h), a.Height);
            int inset=Math.Min(Px(margin),a.Height-height);
            Bounds=new Rectangle(a.Left+(a.Width-width)/2, bottom ? a.Bottom-height-inset : a.Top+inset, width,height);
        }
        internal void Round(int radius)
        {
            int mode=2;  // DWMWCP_ROUND
            try {
                if (DwmSetWindowAttribute(Handle,33,ref mode,sizeof(int))==0) return;
            } catch(EntryPointNotFoundException) { }
            using (GraphicsPath path=new GraphicsPath()) {
                int d=2*Px(radius);
                path.AddArc(0,0,d,d,180,90); path.AddArc(Width-d,0,d,d,270,90);
                path.AddArc(Width-d,Height-d,d,d,0,90); path.AddArc(0,Height-d,d,d,90,90);
                path.CloseFigure(); Region=new Region(path);
            }
        }
        [DllImport("dwmapi")] private static extern int DwmSetWindowAttribute(IntPtr w,int attr,ref int v,int sz);
        [DllImport("user32")] private static extern IntPtr MonitorFromPoint(Point p,uint which);
        [DllImport("shcore")] private static extern int GetDpiForMonitor(IntPtr monitor,int type,out uint x,out uint y);
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams {
            get { var p=base.CreateParams; p.ExStyle |= 0x80; return p; } // WS_EX_TOOLWINDOW
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            e.Graphics.DrawImage(BrandMark, Px(12), Px(11), Px(25), Px(25));
            using (var line=new Pen(BorderColor,Math.Max(.5f,ScaleUnit*.5f)))
                e.Graphics.DrawRectangle(line,0,0,Width-1,Height-1);
        }
        protected override void Dispose(bool disposing)
        {
            if (disposing && Font!=null) Font.Dispose();
            base.Dispose(disposing);
        }
    }

    internal sealed class RecordingBar : FloatForm
    {
        private readonly Action stop,cancel;
        private readonly bool night;
        private float strength;
        private readonly System.Windows.Forms.Timer timer;
        private readonly System.Diagnostics.Stopwatch pulse=new System.Diagnostics.Stopwatch();
        private long lastSound;
        private readonly bool animate;
        [DllImport("user32.dll")]
        private static extern bool SystemParametersInfo(uint action,uint parameter,out int value,uint flags);
        private bool generating, stopSent, noSpeech;
        internal RecordingBar(bool en,bool dark,Screen display,Action stopped,Action cancelled=null) : base(en,dark,display)
        {
            stop=stopped;cancel=cancelled;night=dark;
            PositionAt(display,208,60,32,bottom:true);
            using(var outline=new Region()){
                outline.MakeEmpty();
                foreach(var part in new[]{Ribbon(),Wing(false),Wing(true),Star(104,17,9)}){
                    using(part)outline.Union(part);
                }
                using(var scale=new Matrix()){scale.Scale(ScaleUnit,ScaleUnit);outline.Transform(scale);}
                Region=outline.Clone();
            }
            Text=L("Sayso 口述","Sayso Dictation");
            AccessibleRole=AccessibleRole.StatusBar;
            AccessibleName=L("正在录音，左侧取消，右侧完成","Recording, cancel on the left or finish on the right");
            int enabled;
            animate=!SystemParametersInfo(0x1042,0,out enabled,0) || enabled!=0;
            timer=new System.Windows.Forms.Timer {Interval=40};
            timer.Tick+=(s,e)=>{
                if(noSpeech){timer.Stop();Close();return;}
                if(!generating && pulse.ElapsedMilliseconds-lastSound>=160){
                    timer.Stop();
                    pulse.Reset();
                }
                Invalidate();
            };
        }
        protected override CreateParams CreateParams {
            get { var p=base.CreateParams; p.ExStyle|=0x08000000; return p; } // WS_EX_NOACTIVATE
        }
        protected override void WndProc(ref Message m)
        {
            if (m.Msg==0x21) { m.Result=new IntPtr(3); return; } // MA_NOACTIVATE, still receive click
            base.WndProc(ref m);
        }
        internal void Level(double level)
        {
            // The bridge supplies RMS scaled by four. Separate thresholds avoid flicker near silence.
            if(generating || level<(pulse.IsRunning ? .023 : .04)) return;
            if(!pulse.IsRunning){pulse.Restart();timer.Start();Invalidate();}
            strength=(float)Math.Min(1,Math.Sqrt(level));
            lastSound=pulse.ElapsedMilliseconds;
        }
        internal void ShowNoSpeech()
        {
            noSpeech=true; generating=true; Cursor=Cursors.Default;
            AccessibleName=L("未检测到语音","No speech detected");
            timer.Stop();timer.Interval=2000;timer.Start();Invalidate();
        }
        internal void Generating()
        {
            generating=true;
            pulse.Restart();
            if(animate) timer.Start(); else timer.Stop();
            AccessibleName=L("正在生成","Generating"); Cursor=Cursors.Default; Invalidate();
        }
        private int Hit(Point p){
            if(generating || p.Y<Px(18) || p.Y>Px(49)) return 0;
            if(p.X>=Px(20) && p.X<=Px(59)) return -1;
            return p.X>=Px(149) && p.X<=Px(188) ? 1 : 0;
        }
        private int pressed;
        protected override void OnMouseMove(MouseEventArgs e){
            base.OnMouseMove(e);Cursor=Hit(e.Location)==0?Cursors.Default:Cursors.Hand;
        }
        protected override void OnMouseDown(MouseEventArgs e){
            base.OnMouseDown(e);
            if(e.Button==MouseButtons.Left){pressed=Hit(e.Location);Capture=pressed!=0;}
        }
        protected override void OnMouseUp(MouseEventArgs e){
            base.OnMouseUp(e);
            int action=pressed;pressed=0;Capture=false;
            if(e.Button!=MouseButtons.Left || action==0 || action!=Hit(e.Location) || stopSent)return;
            stopSent=true;
            if(action>0)stop();else if(cancel!=null)cancel();
        }
        // Native adaptation of silent-lion-21 by aryamitra06; see THIRD-PARTY.txt.
        private void DrawGenerating(Graphics g){
            double elapsed=animate ? pulse.Elapsed.TotalSeconds : 0;
            for(int i=0;i<3;i++){
                double phase=(elapsed-i*.25)%1;
                float lift=phase>=0 && phase<.4 ? (float)(1-Math.Abs(phase-.2)/.2) : 0;
                float height=(i==1 ? 13f : 7.5f)*(1+.5f*lift);
                Color tint=i==1 ? Tone("#ac7752","#f4c8a0") : Tone("#995873","#f1b9cd");
                using(var pen=new Pen(Color.FromArgb((int)(156+99*lift),tint),3f)){
                    pen.StartCap=pen.EndCap=LineCap.Round;
                    float x=96+i*8, half=(height-pen.Width)/2;
                    g.DrawLine(pen,x,34.5f-half,x,34.5f+half);
                }
            }
        }
        static GraphicsPath Ribbon(){
            var p=new GraphicsPath();
            p.AddBezier(20,20,49,14,75,14,104,19);
            p.AddBezier(104,19,133,14,158,14,188,20);p.AddLine(188,20,185,45);
            p.AddBezier(185,45,153,52,125,51,104,45);
            p.AddBezier(104,45,83,51,55,52,23,45);p.CloseFigure();return p;
        }
        static GraphicsPath Wing(bool mirror){
            var p=new GraphicsPath();p.AddBezier(49,35,35,31,22,19,12,6);
            p.AddBezier(12,6,12,15,18,24,24,28);p.AddLine(24,28,15,23);
            p.AddBezier(15,23,18,31,25,36,33,38);p.AddLine(33,38,23,37);
            p.AddBezier(23,37,30,46,42,44,49,41);p.CloseFigure();
            if(mirror)using(var m=new Matrix(-1,0,0,1,208,0)){p.Transform(m);}
            return p;
        }
        static GraphicsPath Star(float x,float y,float r){
            var p=new GraphicsPath();
            p.AddPolygon(new[]{new PointF(x,y-r),new PointF(x+r*.3f,y-r*.3f),new PointF(x+r,y),
                new PointF(x+r*.3f,y+r*.3f),new PointF(x,y+r),new PointF(x-r*.3f,y+r*.3f),
                new PointF(x-r,y),new PointF(x-r*.3f,y-r*.3f)});return p;
        }
        Color Tone(string day,string dark){return ColorTranslator.FromHtml(night?dark:day);}
        protected override void OnPaint(PaintEventArgs e){
            var g=e.Graphics;g.SmoothingMode=SmoothingMode.AntiAlias;g.ScaleTransform(ScaleUnit,ScaleUnit);
            using(var shell=new SolidBrush(Tone("#f5e9ed","#483342")))
            using(var ivory=new SolidBrush(Tone("#fffaf3","#786675")))
            using(var accent=new SolidBrush(Tone("#ac7188","#9e647f")))
            using(var gold=new SolidBrush(Tone("#bd896c","#e9be95")))
            using(var ink=new Pen(Tone("#955d73","#f7d6e2"),1.6f))
            using(var edge=new Pen(Tone("#bb929b","#976f87"),1))
            using(var feather=new Pen(Tone("#bda18c","#b9a2a4"),1))
            using(var band=Ribbon())using(var left=Wing(false))using(var right=Wing(true))using(var gem=Star(104,17,8)){
                g.FillPath(shell,band);g.DrawPath(edge,band);
                foreach(var wing in new[]{left,right}){g.FillPath(ivory,wing);g.DrawPath(feather,wing);}
                g.FillPath(gold,gem);
                if(generating && !noSpeech){
                    DrawGenerating(g);
                    return;
                }
                if(noSpeech){
                    using(var f=new Font("Microsoft YaHei UI",12,FontStyle.Regular,GraphicsUnit.Pixel))
                    using(var format=new StringFormat{Alignment=StringAlignment.Center,LineAlignment=StringAlignment.Center})
                        g.DrawString(AccessibleName,f,ink.Brush,new RectangleF(41,24,126,21),format);
                    return;
                }
                ink.StartCap=ink.EndCap=LineCap.Round;
                g.FillEllipse(ivory,27,21,25,25);g.DrawEllipse(edge,27,21,25,25);
                g.DrawLine(ink,35,29,44,38);g.DrawLine(ink,44,29,35,38);
                g.FillEllipse(accent,156,21,25,25);
                using(var check=new Pen(Color.White,1.7f)){check.StartCap=check.EndCap=LineCap.Round;
                    g.DrawLines(check,new[]{new PointF(162,34),new PointF(166,38),new PointF(175,29)});}
                if(!pulse.IsRunning){for(int i=0;i<9;i++)g.FillEllipse(ink.Brush,79+i*6,32,2,2);return;}
                double t=animate?pulse.Elapsed.TotalSeconds:0.7;
                var points=new PointF[73];
                for(int i=0;i<points.Length;i++){double x=i/72.0;
                    double y=Math.Sin(Math.PI*x)*(Math.Sin(x*13-t*4)*8+Math.Sin(x*23+t*3)*3);
                    points[i]=new PointF(68+i,33+(float)y*(.45f+.55f*strength));}
                g.DrawLines(ink,points);
                foreach(int i in new[]{12,36,60})using(var spark=Star(points[i].X,points[i].Y,2.3f+(float)Math.Sin(t*3+i)*.8f)){g.FillPath(ink.Brush,spark);}
            }
        }
        protected override void Dispose(bool disposing) {
            if (disposing && timer!=null) timer.Dispose();
            base.Dispose(disposing);
        }
    }

    internal sealed class ResultBox : FloatForm
    {
        protected override CreateParams CreateParams {
            get {var p=base.CreateParams;p.ExStyle|=0x08000000;return p;}
        }
        private static string Preview(string text)
        {
            string value=text.Trim();
            var parts=System.Globalization.StringInfo.GetTextElementEnumerator(value);
            int count=0, end=0;
            while(parts.MoveNext() && count++<18) {
                string ch=parts.GetTextElement();
                if(ch.Contains("\n") || ch.Contains("\r")) break;
                end=parts.ElementIndex+ch.Length;
                if("。！？!?；;，,".Contains(ch)) break;
            }
            return end<value.Length ? value.Substring(0,end).TrimEnd()+"…" : value;
        }
        internal ResultBox(bool en,bool dark,Screen display,string text,bool error) : base(en,dark,display)
        {
            Text=error ? L("口述未完成","Dictation failed") : L("口述结果","Dictation result");
            PositionAt(display,error?360:298,error?98:48,36,true);
            var label=new Label {Text=error?text:Preview(text),UseMnemonic=false,AutoEllipsis=false,
                TextAlign=ContentAlignment.MiddleLeft, Bounds=new Rectangle(Px(44),Px(5),
                    Width-Px(error?85:120),Height-Px(10))};
            if (!error) {
                // Fit one line including the ellipsis even at a different monitor DPI.
                string preview=label.Text;
                var elements=System.Globalization.StringInfo.ParseCombiningCharacters(preview);
                for(int k=elements.Length-1;k>=0 && TextRenderer.MeasureText(label.Text,Font).Width>label.Width;k--)
                    label.Text=preview.Substring(0,elements[k])+"…";
            }
            Controls.Add(label);
            var action=MakeButton(error?"×":L("复制","Copy"),Width-Px(error?38:64),Px(8),error?28:54,32);
            action.Click+=(s,e)=>{
                if(!error) {
                    try { Clipboard.SetText(text); }
                    catch(ExternalException) {label.Text=L("请再试一次","Try again");return;}
                }
                Close();
            };
            Round(14);
        }
        private Button MakeButton(string caption,int x,int y,int w,int h)
        {
            var button=new ResultAction {Text=caption,FlatStyle=FlatStyle.Flat,BackColor=ButtonFill,ForeColor=Ink,
                Bounds=new Rectangle(x,y,Px(w),Px(h)), UseVisualStyleBackColor=false,
                AccessibleName=caption,TabStop=true};
            button.FlatAppearance.BorderSize=0; Controls.Add(button); return button;
        }
        protected override void WndProc(ref Message m)
        {
            if (m.Msg==0x21) { m.Result=new IntPtr(3); return; }
            base.WndProc(ref m);
        }
    }

    public sealed class DictationOverlay : IDisposable
    {
        private readonly Form owner;
        private readonly Action<string> stopped,cancelled;
        private readonly object sync=new object();
        private readonly List<ResultBox> results=new List<ResultBox>();
        private readonly DictationMediaPause media=new DictationMediaPause();
        private readonly DictationCorrectionWatch corrections;
        private string active="", stage="";
        private bool english,dark,closed;
        private Screen monitor;
        private FocusedInput target;
        private RecordingBar hud;
        private float level;
        private bool posted;
        public DictationOverlay(Form ownerForm,Action<string> onStop,Action<string> onCancel=null,
                                Action<string> onCorrection=null,Action<string> onCorrectionTrace=null) {
            owner=ownerForm;stopped=onStop;cancelled=onCancel;
            corrections=new DictationCorrectionWatch(onCorrection,onCorrectionTrace);
        }

        private void OnUi(Action act) {
            if (owner.IsDisposed || !owner.IsHandleCreated) return;
            try { if (owner.InvokeRequired) owner.BeginInvoke(act); else act(); }
            catch(InvalidOperationException) { }
        }
        private void CloseHud() { if (hud!=null) { hud.Dispose(); hud=null; } }
        private void CloseResults() { foreach(var item in results.ToArray()) item.Close(); results.Clear(); }
        public void Start(string token,bool en,bool night,bool pauseMusic=false)
        {
            if(String.IsNullOrWhiteSpace(token)) return;
            lock(sync) {
                if(closed) return;
                corrections.Cancel();
                active=token; stage="starting"; target=null; english=en; dark=night; level=0; posted=false;
                var foreground=FocusedInput.GetForegroundWindow();
                monitor=foreground!=IntPtr.Zero ? Screen.FromHandle(foreground) : Screen.FromPoint(Cursor.Position);
                if(pauseMusic) media.Start(); else media.Stop();
            }
            var initial=FocusedInput.Capture();
            lock(sync) if(active==token && stage=="starting") target=initial;
            OnUi(()=>{lock(sync) if(active==token) CloseHud();});
        }
        public void Recording(string token)
        {
            lock(sync) {
                if (closed || active!=token || stage!="starting") return;
                stage="recording";
            }
            OnUi(delegate {
                lock(sync) {
                    if(closed || active!=token || stage!="recording") return;
                    CloseHud(); hud=new RecordingBar(english,dark,monitor,()=>ThreadPool.QueueUserWorkItem(_=>stopped(token)),()=>ThreadPool.QueueUserWorkItem(_=>{if(cancelled!=null)cancelled(token);}));
                    hud.Show();
                }
            });
        }
        public void Level(string token,double value)
        {
            lock(sync) {
                if(closed || active!=token || stage!="recording" || Double.IsNaN(value)) return;
                level=(float)Math.Min(1,Math.Max(0,value));
                if (posted) return; posted=true;
            }
            OnUi(delegate {
                lock(sync) {
                    posted=false;
                    if(active==token && hud!=null && stage=="recording") hud.Level(level);
                }
            });
        }
        public void Generating(string token)
        {
            lock(sync) {
                if(closed || active!=token || (stage!="starting" && stage!="recording")) return;
                stage="generating";
                media.Stop();
            }
            OnUi(delegate {
                lock(sync) {
                    if(closed || active!=token || stage!="generating") return;
                    if(hud==null) {hud=new RecordingBar(english,dark,monitor,()=>{}); hud.Generating(); hud.Show();}
                    else hud.Generating();
                }
            });
            // The user can select their destination while speaking. Freeze the text
            // target at Stop, then verify the same field again after generation.
            var edit=FocusedInput.Capture();
            lock(sync) if(active==token && stage=="generating" && !closed && edit!=null) target=edit;
        }
        public string Finish(string token,string text,bool learn=false)
        {
            if (String.IsNullOrWhiteSpace(text)) {
                if (learn) corrections.Trace("finish_empty");
                Cancel(token);
                return "stale";
            }
            FocusedInput captured;
            DictationCorrectionWatch.Observation observation;
            lock(sync) {
                if(closed || active!=token || stage=="finishing") {
                    if (learn) corrections.Trace("finish_stale");
                    return "stale";
                }
                captured=target; stage="finishing";
                observation=learn ? corrections.Begin(captured,text) : null;
            }
            observation=DictationCorrectionWatch.WaitForBaseline(observation);
            bool confirmed=false;
            try {
                bool sent=captured!=null && captured.InsertDictation(text, delegate {
                    lock(sync) return !closed && active==token && stage=="finishing";
                });
                if (!Complete(token,sent?null:text,false)) return "stale";
                confirmed=sent;
                return sent?"inserted":"popup";
            } finally {
                corrections.Confirm(observation,confirmed);
                if (learn && observation == null)
                    corrections.Trace(confirmed ? "insertion_unwatched" : "insertion_not_sent");
            }
        }
        public void Fail(string token,string message) { Complete(token,message,true); }
        public bool NoSpeech(string token) { return Complete(token,null,false,true); }
        private bool Complete(string token,string text,bool error,bool silent=false)
        {
            Screen display; bool en,night;
            lock(sync) {
                if(closed || active!=token) return false;
                active=""; stage=""; target=null; display=monitor; en=english; night=dark;
                media.Stop();
            }
            OnUi(delegate {
                lock(sync) {
                    if(closed) return;
                    if(silent){
                        if(active!="") return;
                        if(hud==null){hud=new RecordingBar(en,night,display,()=>{});hud.Show();}
                        hud.ShowNoSpeech();
                        return;
                    }
                    if(active=="") CloseHud();
                    if(text==null) return;
                    CloseResults();
                    var box=new ResultBox(en,night,display,text,error);
                    results.Add(box); box.FormClosed+=(s,e)=>results.Remove(box); box.Show();
                }
            });
            return true;
        }
        public void Cancel(string token) {
            lock(sync) if(active==token) corrections.Cancel();
            Complete(token,null,false);
        }
        public void Dispose() {
            lock(sync) {closed=true; active=""; stage=""; target=null; corrections.Cancel(); media.Stop();}
            media.WaitForRelease();
            OnUi(delegate {CloseHud(); CloseResults();});
        }
    }
}
