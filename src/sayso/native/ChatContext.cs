using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage.Streams;

internal class ChatContext {
    [DllImport("user32")] static extern bool SetProcessDpiAwarenessContext(IntPtr mode);
    [DllImport("user32")] static extern IntPtr WindowFromPoint(Point pt);
    [DllImport("user32")] static extern IntPtr GetAncestor(IntPtr h,uint mode);
    [DllImport("user32")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32")] static extern bool GetWindowRect(IntPtr h,out WinRect r);
    [StructLayout(LayoutKind.Sequential)] struct WinRect {public int l,t,r,b;}
    internal class Block {public Rectangle Box; public string Text;}
    static double Distance(Rectangle b,Point p) {
        int x=Math.Max(0,Math.Max(b.Left-p.X,p.X-b.Right));
        int y=Math.Max(0,Math.Max(b.Top-p.Y,p.Y-b.Bottom));
        return Math.Sqrt((double)x*x+(double)y*y);
    }
    static IntPtr Root(Point p){return GetAncestor(WindowFromPoint(p),2);}
    [StructLayout(LayoutKind.Sequential)] struct GuiInfo {
        public int size,flags; public IntPtr active,focus,capture,menu,move,caret; public WinRect rect;
    }
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,IntPtr process);
    [DllImport("user32")] static extern bool GetGUIThreadInfo(uint id,ref GuiInfo info);
    [DllImport("user32")] static extern bool ClientToScreen(IntPtr hwnd,ref Point point);
    static bool GetTextAnchor(IntPtr hwnd,out Point anchor,out Rectangle editor){
        anchor=Point.Empty;editor=Rectangle.Empty;
        var gui=new GuiInfo{size=Marshal.SizeOf(typeof(GuiInfo))};
        if(!GetGUIThreadInfo(GetWindowThreadProcessId(hwnd,IntPtr.Zero),ref gui) || gui.focus==IntPtr.Zero ||
            GetAncestor(gui.focus,2)!=hwnd || gui.menu!=IntPtr.Zero)return false;
        bool hasCaret=false;
        if(gui.caret!=IntPtr.Zero && GetAncestor(gui.caret,2)==hwnd && gui.rect.b>gui.rect.t){
            anchor=new Point(gui.rect.l,gui.rect.t);
            hasCaret=ClientToScreen(gui.caret,ref anchor);
        }
        try{
            var el=System.Windows.Automation.AutomationElement.FocusedElement;
            if(el!=null && el.Current.IsPassword)return false;
            if(el!=null && el.Current.HasKeyboardFocus){
                object provider;
                bool edit=el.Current.ControlType==System.Windows.Automation.ControlType.Edit;
                if(el.TryGetCurrentPattern(System.Windows.Automation.ValuePattern.Pattern,out provider)){
                    if(((System.Windows.Automation.ValuePattern)provider).Current.IsReadOnly)return false;
                }
                if(el.TryGetCurrentPattern(System.Windows.Automation.TextPattern.Pattern,out provider)){
                    var ranges=((System.Windows.Automation.TextPattern)provider).GetSelection();
                    if(!hasCaret && ranges.Length==1){
                        var r=ranges[0].Clone();
                        object ro=r.GetAttributeValue(System.Windows.Automation.TextPattern.IsReadOnlyAttribute);
                        if(!edit && !(ro is bool && !(bool)ro))return false;
                        if(r.CompareEndpoints(System.Windows.Automation.Text.TextPatternRangeEndpoint.Start,r,System.Windows.Automation.Text.TextPatternRangeEndpoint.End)!=0)return false;
                        var rects=r.GetBoundingRectangles();
                        bool trailing=false;
                        if(rects.Length==0){
                            if(r.MoveEndpointByUnit(System.Windows.Automation.Text.TextPatternRangeEndpoint.End,System.Windows.Automation.Text.TextUnit.Character,1)==0){
                                r.MoveEndpointByUnit(System.Windows.Automation.Text.TextPatternRangeEndpoint.Start,System.Windows.Automation.Text.TextUnit.Character,-1);trailing=true;
                            }
                            rects=r.GetBoundingRectangles();
                        }
                        if(rects.Length>0 && !rects[0].IsEmpty && rects[0].Height>0){
                            anchor=new Point((int)(trailing?rects[0].Right:rects[0].Left),(int)rects[0].Top);hasCaret=true;
                        }
                    }
                }
                var b=el.Current.BoundingRectangle;
                if(edit && !b.IsEmpty && b.Height<420)editor=Rectangle.FromLTRB((int)b.Left,(int)b.Top,(int)b.Right,(int)b.Bottom);
            }
        }catch(Exception){/* Some editors only expose a Win32 caret. */}
        if(hasCaret && editor.IsEmpty && gui.caret!=hwnd && gui.caret!=IntPtr.Zero){
            WinRect r;if(GetWindowRect(gui.caret,out r) && r.b-r.t<420)editor=Rectangle.FromLTRB(r.l,r.t,r.r,r.b);
        }
        if(!editor.IsEmpty && !Rectangle.Inflate(editor,2,2).Contains(anchor))editor=Rectangle.Empty;
        return hasCaret && Root(anchor)==hwnd;
    }
    static Bitmap Capture(Rectangle r){
        var image=new Bitmap(r.Width,r.Height,PixelFormat.Format32bppArgb);
        using(var g=Graphics.FromImage(image)) g.CopyFromScreen(r.Location,Point.Empty,r.Size);
        return image;
    }
    internal static async Task<List<Block>> Read(Bitmap source){
        double scale=Math.Min(2.0,(double)OcrEngine.MaxImageDimension/Math.Max(source.Width,source.Height));
        using(var scaled=new Bitmap(Math.Max(1,(int)(source.Width*scale)),Math.Max(1,(int)(source.Height*scale)),PixelFormat.Format32bppArgb)){
            using(var g=Graphics.FromImage(scaled)){
                g.InterpolationMode=InterpolationMode.HighQualityBicubic;
                g.DrawImage(source,new Rectangle(Point.Empty,scaled.Size));
            }
            var rows=await ReadScaled(scaled);
            foreach(var row in rows){var r=row.Box;row.Box=Rectangle.FromLTRB((int)(r.Left/scale),(int)(r.Top/scale),(int)Math.Ceiling(r.Right/scale),(int)Math.Ceiling(r.Bottom/scale));}
            return rows;
        }
    }
    static async Task<List<Block>> ReadScaled(Bitmap img){
        var engine=OcrEngine.TryCreateFromLanguage(new Language("zh-Hans")) ?? OcrEngine.TryCreateFromUserProfileLanguages();
        if(engine==null) throw new Exception("请在 Windows 的语言设置中安装中文文字识别。");
        var pixels=img.LockBits(new Rectangle(Point.Empty,img.Size),ImageLockMode.ReadOnly,PixelFormat.Format32bppArgb);
        byte[] bytes=new byte[img.Width*img.Height*4];
        try {for(int y=0;y<img.Height;y++) Marshal.Copy(IntPtr.Add(pixels.Scan0,y*pixels.Stride),bytes,y*img.Width*4,img.Width*4);}
        finally {img.UnlockBits(pixels);}
        var rows=new List<Block>();
        using(var w=new DataWriter()){
            w.WriteBytes(bytes);
            using(var bitmap=SoftwareBitmap.CreateCopyFromBuffer(w.DetachBuffer(),BitmapPixelFormat.Bgra8,img.Width,img.Height,BitmapAlphaMode.Ignore)){
                var result=await engine.RecognizeAsync(bitmap);
                foreach(var line in result.Lines){
                    Block row=null;
                    foreach(var word in line.Words){
                        var r=word.BoundingRect;
                        var box=Rectangle.FromLTRB((int)r.X,(int)r.Y,(int)Math.Ceiling(r.X+r.Width),(int)Math.Ceiling(r.Y+r.Height));
                        if(row==null || box.Left-row.Box.Right>Math.Max(44,box.Height*1.7)){
                            row=new Block{Box=box,Text=word.Text}; rows.Add(row);
                        }else{
                            bool space=Regex.IsMatch(row.Text,@"[A-Za-z0-9]$") && Regex.IsMatch(word.Text,@"^[A-Za-z0-9]");
                            row.Text+=(space?" ":"")+word.Text;row.Box=Rectangle.Union(row.Box,box);
                        }
                    }
                }
            }
        }
        return rows;
    }
    // Starting at the pointed paragraph, walk only its column. A nearby byline
    // distinguishes a post with paragraph breaks from a stack of chat bubbles.
    static bool IsPostByline(string text){
        return Regex.IsMatch(text,@"[@＠][A-Za-z0-9_]{2,}.*(?:[·•・]|\d\s*(?:秒|分钟|小时|天|[smhd]\b)|月\d+日)",RegexOptions.IgnoreCase);
    }
    static bool IsTranslationLabel(string text){
        var label=Regex.Replace(text,@"\s+","");
        // Translation and original-text controls identify the toolbar even when OCR
        // reads its icons as characters. Keep the single-label match conservative.
        return Regex.IsMatch(label,@"^.{0,4}翻[译譯]自[\p{L}]{1,12}[显顯]示原文.{0,3}$") ||
            Regex.IsMatch(label,@"^[\p{P}\p{S}0Oo]{0,4}翻[译譯]自[\p{L}]{1,10}[语語文][\p{P}\p{S}0Oo]{0,3}$");
    }
    static bool IsPostFooter(string text){
        return Regex.IsMatch(text,@"^\s*[评評][价價]此翻[译譯]\s*[:：].{0,5}$");
    }
    static bool IsPostHeader(string text){
        return IsPostByline(text) || IsTranslationLabel(text);
    }
    static Block ExpandPost(List<Block> paragraphs,List<Block> rows,Block seed){
        if(seed==null || IsPostHeader(seed.Text))return seed;
        var heights=rows.Where(r=>seed.Box.Contains(r.Box)).Select(r=>r.Box.Height).OrderBy(h=>h).ToList();
        if(heights.Count==0)return seed;
        int line=heights[heights.Count/2];
        var column=paragraphs.Where(p=>Math.Abs(p.Box.Left-seed.Box.Left)<=line*1.4)
            .OrderBy(p=>p.Box.Top).ToList();
        int start=column.IndexOf(seed),last=start;
        // Byline and title sometimes arrive as one OCR group. They are split before grouping.
        while(start>0){
            var above=column[start-1];
            int gap=column[start].Box.Top-above.Box.Bottom;
            if(gap< -2 || gap>line*2.15 || IsPostHeader(above.Text) || IsPostFooter(above.Text))break;
            start--;
        }
        if(start==0 || !IsPostHeader(column[start-1].Text) ||
            column[start].Box.Top-column[start-1].Box.Bottom>line*1.6)return seed;
        while(last+1<column.Count){
            var next=column[last+1];
            int gap=next.Box.Top-column[last].Box.Bottom;
            if(gap< -2 || gap>line*2.15 || IsPostHeader(next.Text) || IsPostFooter(next.Text))break;
            last++;
        }
        var body=column.GetRange(start,last-start+1);
        return new Block{Box=body.Select(p=>p.Box).Aggregate(Rectangle.Union),
                         Text=string.Join("\n\n",body.Select(p=>p.Text))};
    }
    internal static Block Select(List<Block> rows,Point anchor,int width,bool mouse=false){
        var groups=new List<Block>();
        if(mouse){
            var tails=new Dictionary<Block,Rectangle>();
            foreach(var row in rows.OrderBy(b=>b.Box.Top).ThenBy(b=>b.Box.Left)){
                var r=row.Box;
                if(Regex.IsMatch(row.Text,@"^\s*[显顯]示\s*原文[\p{P}\p{S}0Oo\s]{0,4}$") &&
                    rows.Any(label=>IsTranslationLabel(label.Text) && Math.Abs(label.Box.Top-r.Top)<=r.Height*.5 &&
                        r.Left>=label.Box.Right-3 && r.Left-label.Box.Right<=r.Height*4))continue;
                var parent=groups.Where(g=>{
                    if(IsPostHeader(g.Text) || IsPostHeader(row.Text) || IsPostFooter(g.Text) || IsPostFooter(row.Text))return false;
                    var t=tails[g];
                    double h=Math.Min(t.Height,r.Height);
                    return r.Top>=t.Top+h*.65 && r.Top-t.Bottom<=h*.85
                        && Math.Abs(r.Height-t.Height)<=Math.Max(5,h*.45)
                        && Math.Min(Math.Abs(r.Left-t.Left),Math.Min(Math.Abs(r.Right-t.Right),
                            Math.Abs((r.Left+r.Width/2)-(t.Left+t.Width/2))))<=Math.Max(8,h*.75)
                        && Math.Min(r.Right,t.Right)>Math.Max(r.Left,t.Left);
                }).OrderBy(g=>Math.Abs(r.Top-tails[g].Bottom)).FirstOrDefault();
                if(parent==null){parent=new Block{Box=r,Text=row.Text};groups.Add(parent);}
                else{parent.Text+="\n"+row.Text;parent.Box=Rectangle.Union(parent.Box,r);}
                tails[parent]=r;
            }
            var seed=groups.Where(g=>!IsTranslationLabel(g.Text) && !IsPostFooter(g.Text) && Distance(g.Box,anchor)<=32).OrderBy(g=>Distance(g.Box,anchor)).FirstOrDefault();
            return ExpandPost(groups,rows,seed);
        }
        Block last=null,prev=null;
        foreach(var row in rows.OrderBy(r=>r.Box.Top).ThenBy(r=>r.Box.Left)){
            if(Regex.IsMatch(row.Text.Trim(),@"^(?:\d{1,2}[:：]\d{2}|发送|Send|已读|未读)$",RegexOptions.IgnoreCase)){last=null;continue;}
            var r=row.Box;
            bool join=last!=null && r.Top>=prev.Box.Top+prev.Box.Height*.65 && r.Top-prev.Box.Bottom<Math.Min(prev.Box.Height,r.Height)*.65
                && Math.Abs(r.Left-prev.Box.Left)<Math.Max(6,r.Height*.6) && Math.Abs(r.Height-prev.Box.Height)<Math.Max(4,r.Height*.35);
            if(join){last.Text+="\n"+row.Text;last.Box=Rectangle.Union(last.Box,r);}
            else {last=new Block{Box=r,Text=row.Text};groups.Add(last);}
            prev=row;
        }
        return groups.Where(g=>g.Box.Bottom<=anchor.Y+1).OrderByDescending(g=>g.Box.Bottom)
            .ThenBy(g=>Distance(g.Box,anchor)).FirstOrDefault();
    }
    static string AccessibleText(Block block,Rectangle area,IntPtr hwnd){
        // Only inspect the text element at the chosen block; ignore entire chat containers and edit fields.
        try{
            int x=area.Left+block.Box.Left+block.Box.Width/2,y=area.Top+block.Box.Top+block.Box.Height/2;
            if(Root(new Point(x,y))!=hwnd)return block.Text;
            var element=System.Windows.Automation.AutomationElement.FromPoint(new System.Windows.Point(x,y));
            if(element==null || element.Current.IsPassword || element.Current.ControlType!=System.Windows.Automation.ControlType.Text)return block.Text;
            var bounds=element.Current.BoundingRectangle;
            if(bounds.IsEmpty || bounds.Width>block.Box.Width*1.5+16 || bounds.Height>block.Box.Height*1.5+8)return block.Text;
            string label=(element.Current.Name??"").Trim();
            if(label.Length==0 || Math.Abs(label.Length-block.Text.Length)>Math.Max(2,block.Text.Length/4))return block.Text;
            return label;
        }catch(Exception){return block.Text;}
    }
    sealed class Outline:Form {
        internal Rectangle Selected;
        public Outline(Rectangle area){FormBorderStyle=FormBorderStyle.None; StartPosition=FormStartPosition.Manual;Bounds=area;
            BackColor=Color.Magenta;TransparencyKey=Color.Magenta;TopMost=true;ShowInTaskbar=false;DoubleBuffered=true;}
        protected override bool ShowWithoutActivation{get{return true;}}
        protected override CreateParams CreateParams{get{var p=base.CreateParams;p.ExStyle|=0x080000a0;return p;}}
        protected override void OnPaint(PaintEventArgs e){using(var p=new Pen(Color.Silver,2)){p.DashStyle=DashStyle.Dash;e.Graphics.DrawRectangle(p,1,1,Width-3,Height-3);}
            if(!Selected.IsEmpty) using(var p=new Pen(Color.Teal,2)){p.DashStyle=DashStyle.Dash;e.Graphics.DrawRectangle(p,Selected);} }
    }
    sealed class ReplyPanel:Form {
        private delegate IntPtr KeyboardProc(int code,IntPtr message,IntPtr data);
        [DllImport("user32")] private static extern IntPtr SetWindowsHookEx(int type,KeyboardProc proc,IntPtr module,uint thread);
        [DllImport("user32")] private static extern bool UnhookWindowsHookEx(IntPtr handle);
        [DllImport("user32")] private static extern IntPtr CallNextHookEx(IntPtr hook,int code,IntPtr message,IntPtr data);
        [DllImport("user32")] private static extern short GetAsyncKeyState(int key);
        [DllImport("kernel32",CharSet=CharSet.Unicode)] private static extern IntPtr GetModuleHandle(string name);
        private KeyboardProc keyboardProc;
        private IntPtr escapeHook;
        private bool escapeDown;
        protected override void OnShown(EventArgs e){
            keyboardProc=HandleEscape;
            escapeHook=SetWindowsHookEx(13,keyboardProc,GetModuleHandle(null),0);
            base.OnShown(e);
        }
        private IntPtr HandleEscape(int code,IntPtr message,IntPtr data){
            if(code>=0 && Marshal.ReadInt32(data)==(int)Keys.Escape){
                if(message.ToInt32()==0x100 && (escapeDown ||
                    (GetAsyncKeyState(0x10)>=0 && GetAsyncKeyState(0x11)>=0 && GetAsyncKeyState(0x12)>=0 &&
                     GetAsyncKeyState(0x5b)>=0 && GetAsyncKeyState(0x5c)>=0))){
                    escapeDown=true; return new IntPtr(1);
                }
                if(escapeDown){
                    if(message.ToInt32()==0x101 || message.ToInt32()==0x105){
                        escapeDown=false;
                        BeginInvoke((Action)Close);
                    }
                    return new IntPtr(1);
                }
            }
            return CallNextHookEx(escapeHook,code,message,data);
        }
        protected override void OnHandleDestroyed(EventArgs e){
            if(escapeHook!=IntPtr.Zero){
                UnhookWindowsHookEx(escapeHook);escapeHook=IntPtr.Zero;
            }
            base.OnHandleDestroyed(e);
        }
        protected override CreateParams CreateParams {
            get { var p=base.CreateParams; p.ExStyle|=0x08000000; return p; }
        }
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override void WndProc(ref Message m){
            if(m.Msg==0x21 && GetChildAtPoint(PointToClient(Cursor.Position)) is Button){
                m.Result=new IntPtr(3);return; // MA_NOACTIVATE keeps the destination caret active.
            }
            base.WndProc(ref m);
        }
    }
    static Form Panel(Rectangle area,Rectangle screen,string original,Shenggao.Native.FocusedInput initialTarget,out TextBox reply){
        var f=new ReplyPanel{Text="Sayso 上下文回复",StartPosition=FormStartPosition.Manual,TopMost=true,ShowInTaskbar=false,FormBorderStyle=FormBorderStyle.FixedToolWindow,
            Font=new Font("Microsoft YaHei UI",10),ClientSize=new Size(Math.Min(352,screen.Width-16),286),BackColor=Color.White};
        int x=area.Right+8;if(x+f.Width>screen.Right)x=area.Left-f.Width-8;
        f.Location=new Point(Math.Max(screen.Left,Math.Min(x,screen.Right-f.Width)),Math.Max(screen.Top,Math.Min(area.Top,screen.Bottom-f.Height)));
        f.Controls.Add(new Label{Text="识别原文",AutoSize=true,Location=new Point(12,12)});
        f.Controls.Add(new TextBox{Text=original,ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,Bounds=new Rectangle(12,37,f.ClientSize.Width-24,76)});
        f.Controls.Add(new Label{Text="回复草稿",AutoSize=true,Location=new Point(12,126)});
        var box=new TextBox{ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,Bounds=new Rectangle(12,152,f.ClientSize.Width-24,76)};f.Controls.Add(box);reply=box;
        var copy=new Shenggao.Native.ResultAction{Text="复制回复",Enabled=false,Bounds=new Rectangle(f.ClientSize.Width-108,242,96,32)};f.Controls.Add(copy);
        var use=new Shenggao.Native.ResultAction{Text="使用",Enabled=false,Bounds=new Rectangle(copy.Left-80,242,72,32)};
        f.Controls.Add(use);
        var status=new Label{AutoEllipsis=true,Bounds=new Rectangle(12,249,Math.Max(0,use.Left-18),24)};
        f.Controls.Add(status);
        string ready=null;
        box.Tag=(Action<string>)(text=>{ready=text;copy.Enabled=true;use.Enabled=true;});
        var beforeClick=initialTarget;
        use.MouseEnter+=(s,e)=>{
            if(GetForegroundWindow()!=f.Handle)
                beforeClick=Shenggao.Native.FocusedInput.Capture();
        };
        use.Click+=(s,e)=>{
            var target=Shenggao.Native.FocusedInput.Capture();
            if(target==null && beforeClick!=null && beforeClick.RestoreAfterPasteClick(f.Handle))
                target=beforeClick;
            if(target!=null && target.InsertReply(ready)){f.Close();return;}
            status.Text="请先定位输入光标";
        };
        copy.Click+=(s,e)=>{try{Clipboard.SetText(ready);copy.Text="已复制";}catch(ExternalException){copy.Text="重试";}};
        f.KeyPreview=true;f.KeyDown+=(s,e)=>{if(e.KeyCode==Keys.Escape)f.Close();};return f;
    }
    [STAThread] static void Main(string[] args){
        SetProcessDpiAwarenessContext(new IntPtr(-4));Application.EnableVisualStyles();
        Console.OutputEncoding=new UTF8Encoding(false);Console.InputEncoding=new UTF8Encoding(false);
        if(args.Length==1 && args[0]=="--self-test"){
            using(var im=new Bitmap(600,200))using(var g=Graphics.FromImage(im))using(var font=new Font("Microsoft YaHei UI",18)){
                g.Clear(Color.White);g.DrawString("明天下午开会吗？",font,Brushes.Black,15,15);g.DrawString("另外一条消息",font,Brushes.Black,350,130);
                var blocks=Read(im).GetAwaiter().GetResult();foreach(var b in blocks) Console.WriteLine(b.Text+" "+b.Box);var sample=Select(blocks,new Point(65,110),600);
                Console.WriteLine(sample==null?"":sample.Text); Environment.ExitCode=sample!=null && sample.Text.Contains("开会") && !sample.Text.Contains("另外") && Select(blocks,new Point(400,190),600)!=sample?0:1;return;}
        }
        if(args.Length<1)return;
        var method=args.Length>=2?args[1]:"caret";
        var hwnd=new IntPtr(long.Parse(args[0]));
        var initialTarget=hwnd==GetForegroundWindow()?Shenggao.Native.FocusedInput.Capture():null;
        Point anchor=Point.Empty;
        Rectangle editor=Rectangle.Empty,area;
        WinRect wr;
        if(method=="mouse"){
            if(args.Length!=4){MessageBox.Show("未能取得鼠标位置，请重试。","Sayso");return;}
            anchor=new Point(int.Parse(args[2]),int.Parse(args[3]));
            hwnd=Root(anchor);
        }
        if(hwnd==IntPtr.Zero || (method!="mouse" && hwnd!=GetForegroundWindow()) || !GetWindowRect(hwnd,out wr)){
            MessageBox.Show("目标窗口已切换，请重试。","Sayso");return;
        }
        var bounds=Rectangle.Intersect(SystemInformation.VirtualScreen,Rectangle.FromLTRB(wr.l,wr.t,wr.r,wr.b));
        if(method=="mouse"){
            area=Rectangle.Intersect(bounds,new Rectangle(anchor.X-540,anchor.Y-300,1080,600));
        }else if(method=="window"){
            area=bounds;
            anchor=new Point(bounds.Left+bounds.Width/2,bounds.Top+bounds.Height/2);
        }else{
            if(!GetTextAnchor(hwnd,out anchor,out editor)){
                MessageBox.Show("请把文字光标放在聊天输入框中。若已在输入框内，此应用可能未向 Windows 提供光标位置。","Sayso");return;
            }
            bounds=Rectangle.Intersect(bounds,Screen.FromPoint(anchor).WorkingArea);
            int bottom=Math.Min(bounds.Bottom,editor.IsEmpty?anchor.Y:Math.Min(editor.Top,anchor.Y));
            int left=bounds.Left,right=bounds.Right;
            if(!editor.IsEmpty && editor.Width>=240){
                left=Math.Max(left,editor.Left-32);right=Math.Min(right,editor.Right+32);
            }
            int width=Math.Min(1120,right-left);
            left=Math.Max(left,Math.Min(anchor.X-width/2,right-width));
            area=Rectangle.FromLTRB(left,Math.Max(bounds.Top,bottom-560),left+width,bottom);
        }
        var screen=Screen.FromPoint(anchor).WorkingArea;
        if(area.Width<24 || area.Height<24){MessageBox.Show("可见区域太小，请调整窗口后重试。","Sayso");return;}
        Block match=null;string message;
        using(var outline=new Outline(area)){
            try{using(var image=Capture(area)){outline.Show();outline.Update();
                var rows=Read(image).ConfigureAwait(false);
                while(!rows.GetAwaiter().IsCompleted){Application.DoEvents();System.Threading.Thread.Sleep(12);}
                var recognized=rows.GetAwaiter().GetResult();
                // Reject the entire capture if another application covered the source.
                if(method!="mouse" && hwnd!=GetForegroundWindow())throw new Exception("聊天窗口已切换，请重新识别。");
                recognized.RemoveAll(b=>Root(new Point(area.Left+b.Box.Left+b.Box.Width/2,area.Top+b.Box.Top+b.Box.Height/2))!=hwnd);
                if(method=="window"){
                    if(recognized.Count>0)match=new Block{Box=new Rectangle(Point.Empty,area.Size),
                        Text=string.Join("\n",recognized.OrderBy(b=>b.Box.Top).ThenBy(b=>b.Box.Left).Select(b=>b.Text))};
                }else{
                    match=Select(recognized,new Point(anchor.X-area.Left,anchor.Y-area.Top),area.Width,method=="mouse");
                    if(match!=null)match.Text=AccessibleText(match,area,hwnd);
                }
                message=match!=null?match.Text:method=="mouse"?"鼠标附近没有找到文本块。":method=="window"?"当前窗口没有找到可识别的文字。":"文字光标上方没有找到可识别的消息。";
            }}catch(Exception ex){message="识别失败。"+ex.Message;}
            if(match!=null){outline.Selected=Rectangle.Intersect(Rectangle.Inflate(match.Box,4,4),new Rectangle(1,1,area.Width-3,area.Height-3));outline.Invalidate();}
            TextBox reply;
            using(var panel=Panel(area,screen,message,initialTarget,out reply)){
                reply.Text=match==null?"未生成回复。":"正在生成…";
                if(match!=null){
                    Console.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(match.Text)));Console.Out.Flush();
                    panel.Shown+=async(s,e)=>{try{var line=await Task.Run(()=>Console.ReadLine());if(panel.IsDisposed || line==null)return;
                        string text=Encoding.UTF8.GetString(Convert.FromBase64String(line.Substring(1)));reply.Text=text;
                        if(line.StartsWith("+"))((Action<string>)reply.Tag)(text);
                    }catch{if(!panel.IsDisposed)reply.Text="回复生成中断。";}};
                }
                Application.Run(panel);
            }
        }
    }
}
