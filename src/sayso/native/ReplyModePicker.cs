using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace Shenggao.Native
{
    public sealed class ReplyModePicker : IDisposable
    {
        private readonly Form owner;
        private readonly Func<string,bool> selected;
        private ReplyModeMenu menu;
        private ReplyModeConfirmation confirmation;
        private volatile bool closed;
        private volatile bool visible;

        public ReplyModePicker(Form owner, Action<string> onSelected)
            : this(owner,mode=>{ onSelected(mode); return true; }) { }

        public ReplyModePicker(Form owner, Func<string,bool> onSelected)
        {
            this.owner=owner;
            selected=onSelected;
        }

        public bool IsVisible { get { return visible; } }

        public void Show(string mode, bool english, bool dark, long anchor)
        {
            Show(mode,english,dark,anchor,null);
        }

        public void Show(string mode, bool english, bool dark, long anchor, int pointerX, int pointerY)
        {
            Show(mode,english,dark,anchor,new Point(pointerX,pointerY));
        }

        private void Show(string mode, bool english, bool dark, long anchor, Point? pointer)
        {
            OnUi(delegate {
                if (closed) return;
                CloseOverlays();
                IntPtr window=anchor!=0 ? new IntPtr(anchor) : FocusedInput.GetForegroundWindow();
                if (window!=FocusedInput.GetForegroundWindow()) return;
                Point center=pointer ?? Cursor.Position;
                var form=new ReplyModeMenu(english,dark,Screen.FromPoint(center),center,window,mode);
                menu=form;
                form.FormClosed+=(sender,args)=>{
                    if (menu!=form) return;
                    menu=null;
                    visible=false;
                };
                form.Show();
                visible=menu==form && !form.IsDisposed;
            });
        }

        public void Release() { Release(null); }

        public void Release(int pointerX, int pointerY)
        {
            Release(new Point(pointerX,pointerY));
        }

        private void Release(Point? pointer)
        {
            // The bridge can process another shortcut as soon as Release returns.
            // Commit the selected mode on the UI thread before returning to it.
            OnUi(delegate {
                if (closed || menu==null) return;
                var form=menu;
                var hub=new Point(form.Left+form.Width/2,form.Top+form.Height/2);
                form.Release(pointer ?? Cursor.Position,selected,
                    choice=>ShowConfirmation(form.English,form.Dark,hub,choice));
            }, wait:true);
        }

        private void ShowConfirmation(bool english,bool dark,Point hub,string choice)
        {
            if (closed) return;
            if (confirmation!=null) confirmation.Close();
            var feedback=new ReplyModeConfirmation(english,dark,Screen.FromPoint(hub),hub,choice);
            confirmation=feedback;
            feedback.FormClosed+=(sender,args)=>{ if(confirmation==feedback) confirmation=null; };
            feedback.Show();
        }

        public void Hide() { OnUi(()=>{ if(menu!=null && !menu.IsConfirming) menu.Close(); }); }

        public void Dispose()
        {
            closed=true;
            OnUi(CloseOverlays);
        }

        private void CloseOverlays()
        {
            if (menu!=null) menu.Close();
            if (confirmation!=null) confirmation.Close();
        }

        private void OnUi(Action action, bool wait=false)
        {
            if (owner.IsDisposed || !owner.IsHandleCreated) return;
            try {
                if (!owner.InvokeRequired) action();
                else if (wait) owner.Invoke(action);
                else owner.BeginInvoke(action);
            } catch (InvalidOperationException) { }
        }
    }

    internal sealed class ReplyModeMenu : FloatForm
    {
        private const int Count=8;
        private const int CanvasSize=240;
        private const int DiscRadius=25;
        private static readonly Point[] Offsets={
            new Point(0,-70),new Point(47,-47),new Point(70,0),new Point(47,47),
            new Point(0,70),new Point(-47,47),new Point(-70,0),new Point(-47,-47)
        };
        private const int MotionDuration=360;
        private const int EntryEasePower=3;
        private const double NextDiscTravel=2.0/3.0;
        // Invert the same easing used by PaintRing so the overlap follows position.
        private static readonly int Stagger=(int)Math.Round(
            MotionDuration*(1-Math.Pow(1-NextDiscTravel,1.0/EntryEasePower)));
        private static readonly int EndTime=MotionDuration+(Count-1)*Stagger;
        private const int ExitDuration=119;
        private const int ConfirmationPulse=136;
        private readonly string[] ids={"normal","romance","debate"};
        private readonly string[] labels;
        private readonly int[] modeSlots={0,2,4};
        private readonly RectangleF[] circles=new RectangleF[Count];
        private readonly Color discFill,hoverFill,hoverOutline,confirmationFill,confirmationOutline,glyphColor,shade,highlight;
        internal readonly bool Dark;
        private readonly string currentMode;
        private readonly bool animate,highContrast;
        private readonly IntPtr anchor;
        private readonly Point openingPointer;
        private readonly Timer frameTimer;
        private readonly Stopwatch clock=new Stopwatch();
        private Bitmap pixels;
        private IntPtr dc, dib, originalBitmap;
        private int hover=-1;
        private bool exiting;
        private long paintedTime, exitFrom;
        private int confirmedSlot=-1;
        private double confirmedProgress;
        private Action afterExit;
        internal bool IsConfirming { get { return confirmedSlot>=0; } }

        internal ReplyModeMenu(bool english, bool dark, Screen screen, Point pointer, IntPtr anchor,
            string mode) : base(english,dark,screen)
        {
            this.anchor=anchor;
            Dark=dark;
            openingPointer=pointer;
            currentMode=mode;
            Text=L("上下文回复模式","Context reply mode");
            AccessibleName=Text;
            labels=new[] {L("正常模式","Normal"),L("恋爱模式","Romance"),L("对线模式","Debate")};
            discFill=ColorTranslator.FromHtml(dark ? "#303030" : "#e8e8e8");
            hoverFill=ColorTranslator.FromHtml(dark ? "#545454" : "#fcfcfc");
            hoverOutline=ColorTranslator.FromHtml(dark ? "#8d8d8d" : "#bbbbbb");
            confirmationFill=ColorTranslator.FromHtml(dark ? "#626262" : "#ffffff");
            confirmationOutline=ColorTranslator.FromHtml(dark ? "#46a758" : "#30a46c");
            glyphColor=ColorTranslator.FromHtml(dark ? "#f0f0f0" : "#050505");
            shade=Color.FromArgb(dark ? 108 : 32,Color.Black);
            highlight=Color.FromArgb(dark ? 30 : 235,Color.White);
            highContrast=SystemInformation.HighContrast;
            int enabled;
            animate=(!SystemParametersInfo(0x1042,0,out enabled,0) || enabled!=0) && !highContrast;

            // Keep the ring under the pointer when there is room. Near an edge, move it
            // inward by the minimum amount needed to keep its circles reachable.
            var area=screen.WorkingArea;
            int side=Math.Min(Px(CanvasSize),Math.Min(area.Width,area.Height));
            ScaleUnit=side/(float)CanvasSize;
            Bounds=new Rectangle(
                Math.Max(area.Left,Math.Min(pointer.X-side/2,area.Right-side)),
                Math.Max(area.Top,Math.Min(pointer.Y-side/2,area.Bottom-side)),side,side);

            frameTimer=new Timer { Interval=16 };
            frameTimer.Tick+=(sender,args)=>Tick();
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            if(!CreateSurface()) {
                Close();
                return;
            }
            clock.Start();
            PaintRing(animate ? 0 : EndTime);
            frameTimer.Start();
        }

        private void Tick()
        {
            if (exiting) {
                PaintExit(clock.ElapsedMilliseconds);
                return;
            }

            IntPtr foreground=FocusedInput.GetForegroundWindow();
            if (foreground!=IntPtr.Zero && foreground!=anchor) {
                Close();
                return;
            }
            int active=SectorAt(Cursor.Position);
            bool hoverChanged=hover!=active;
            hover=active;
            Cursor=Array.IndexOf(modeSlots,hover)>=0 ? Cursors.Hand : Cursors.Default;
            long entryTime=animate ? Math.Min(EndTime,clock.ElapsedMilliseconds) : EndTime;
            if (entryTime!=paintedTime || hoverChanged) PaintRing(entryTime);
            if (entryTime==EndTime && frameTimer.Interval==16) frameTimer.Interval=32;
        }

        internal void Release(Point pointer,Func<string,bool> save,Action<string> confirm)
        {
            if (exiting) return;
            exiting=true;
            int slot=FocusedInput.GetForegroundWindow()==anchor ? SectorAt(pointer) : -1;
            int mode=Array.IndexOf(modeSlots,slot);
            if (mode>=0 && save(ids[mode])) {
                confirmedSlot=slot;
                confirmedProgress=ProgressAt(slot,paintedTime);
                if (confirmedProgress<=0) confirmedProgress=1;
                afterExit=()=>confirm(ids[mode]);
            }
            if (IsDisposed) return;
            if (!animate || (paintedTime==0 && !IsConfirming)) {
                FinishExit();
                return;
            }
            exitFrom=paintedTime;
            hover=slot;
            clock.Restart();
            frameTimer.Interval=16;
            PaintExit(0);
        }

        private void PaintExit(long elapsed)
        {
            if (IsConfirming) {
                if (elapsed<ConfirmationPulse) {
                    float pulse=Math.Min(1f,elapsed/75f);
                    PaintRing(exitFrom,pulse,confirmedProgress);
                    return;
                }
                double remaining=1-(elapsed-ConfirmationPulse)/(double)ExitDuration;
                if (remaining>0) {
                    PaintRing((long)(exitFrom*remaining),(float)remaining,confirmedProgress*remaining);
                    return;
                }
            } else {
                long time=exitFrom-elapsed*EndTime/ExitDuration;
                if (time>0) {
                    PaintRing(time);
                    return;
                }
            }
            FinishExit();
        }

        private void FinishExit()
        {
            var notify=afterExit;
            afterExit=null;
            Close();
            if (notify!=null) notify();
        }

        private int SectorAt(Point pointer)
        {
            // When clamped to a screen edge, a stationary pointer may start outside the hub.
            if (Math.Abs((long)pointer.X-openingPointer.X)+Math.Abs((long)pointer.Y-openingPointer.Y)<Px(3))
                return -1;
            double x=(double)pointer.X-Left-Width*.5;
            double y=(double)pointer.Y-Top-Height*.5;
            if (WithinHub(x,y)) return -1;

            // Start at twelve o'clock and center one 45-degree sector on each disc.
            double sectorAngle=2*Math.PI/Count;
            double angle=Math.Atan2(x,-y);
            int sector=(int)Math.Floor(angle/sectorAngle+.5);
            return (sector+Count)%Count;
        }

        private bool WithinHub(double x,double y)
        {
            double radius=DiscRadius*ScaleUnit;
            return x*x+y*y<=radius*radius;
        }

        private static double ProgressAt(int slot,long time)
        {
            return Math.Max(0,Math.Min(1,(time-slot*Stagger)/(double)MotionDuration));
        }

        private void PaintRing(long time,float pulse=0,double selectedMotion=0)
        {
            if(pixels==null) return;
            paintedTime=time;
            using(var g=Graphics.FromImage(pixels)) {
                g.Clear(Color.Transparent);
                g.SmoothingMode=SmoothingMode.AntiAlias;
                float centerX=Width*.5f, centerY=Height*.5f;
                for(int slot=0; slot<Count; slot++) {
                    bool confirmed=slot==confirmedSlot;
                    double progress=confirmed ? selectedMotion : ProgressAt(slot,time);
                    float emphasis=confirmed ? pulse : 0;
                    if(progress<=0) { circles[slot]=RectangleF.Empty; continue; }
                    float eased=(float)(1-Math.Pow(1-progress,EntryEasePower));
                    var offset=Offsets[slot];
                    float travel=(.35f+.65f*eased)*ScaleUnit;
                    float radius=DiscRadius*ScaleUnit*(.32f+.68f*eased)*(1+.14f*emphasis);
                    var disc=DiscBounds(centerX+offset.X*travel,centerY+offset.Y*travel,radius);
                    circles[slot]=disc;
                    DrawDisc(g,disc,Array.IndexOf(modeSlots,slot),slot==hover,emphasis);
                }
                // The hub is decorative and deliberately absent from the hit-test slots.
                DrawDisc(g,DiscBounds(centerX,centerY,DiscRadius*ScaleUnit),-1,false);
            }
            var origin=new Point(Left,Top);
            var size=Size;
            var source=Point.Empty;
            var blend=new Blend { Op=0, Alpha=255, Format=1 };
            UpdateLayeredWindow(Handle,IntPtr.Zero,ref origin,ref size,dc,ref source,0,ref blend,2);
        }

        private static RectangleF DiscBounds(float x,float y,float radius)
        {
            return new RectangleF(x-radius,y-radius,radius*2,radius*2);
        }

        private void DrawDisc(Graphics g,RectangleF disc,int mode,bool hot,float emphasis=0)
        {
            Color fill=highContrast ? (hot ? SystemColors.Highlight : SystemColors.Window) :
                (emphasis>0 ? confirmationFill : hot ? hoverFill : discFill);
            if(!highContrast) {
                // The paired shadows reproduce the raised gray discs in the reference.
                DrawShadow(g,disc,-5,highlight);
                DrawShadow(g,disc,5,shade);
            }
            using(var brush=new SolidBrush(fill)) g.FillEllipse(brush,disc);
            if(highContrast || hot) {
                Color edgeColor=highContrast ? SystemColors.WindowText : emphasis>0 ? confirmationOutline : hoverOutline;
                using(var edge=new Pen(edgeColor,ScaleUnit*(1+emphasis))) g.DrawEllipse(edge,disc);
            }
            if(mode==-1) return;

            float radius=disc.Width/2;
            var state=g.Save();
            g.TranslateTransform(disc.X+radius,disc.Y+radius);
            g.ScaleTransform(radius/DiscRadius,radius/DiscRadius);
            Color ink=highContrast ? (hot ? SystemColors.HighlightText : SystemColors.WindowText) : glyphColor;
            using(var brush=new SolidBrush(ink)) DrawGlyph(g,brush,fill,mode);
            g.Restore(state);
        }

        private void DrawShadow(Graphics g,RectangleF disc,int offset,Color color)
        {
            // As the discs animate from the hub the relief scales with each disc.
            float scale=disc.Width/(DiscRadius*2);
            disc.Inflate(11*scale,11*scale);
            disc.Offset(offset*scale,offset*scale);
            using(var outline=new GraphicsPath()) {
                outline.AddEllipse(disc);
                using(var brush=new PathGradientBrush(outline)) {
                    brush.CenterColor=color;
                    brush.SurroundColors=new[] {Color.FromArgb(0,color)};
                    brush.FocusScales=new PointF(.57f,.57f);
                    g.FillPath(brush,outline);
                }
            }
        }

        private static void DrawGlyph(Graphics g,Brush ink,Color fill,int mode)
        {
            if(mode==0) {
                g.FillEllipse(ink,-12,-10,24,19);
                g.FillPolygon(ink,new[] {new Point(-8,4),new Point(-9,11),new Point(0,6)});
                using(var pen=new Pen(fill,1.9f) { StartCap=LineCap.Round, EndCap=LineCap.Round }) {
                    g.DrawLine(pen,-6,-3,6,-3);
                    g.DrawLine(pen,-6,2,2,2);
                }
                return;
            }
            if(mode==1) {
                using(var heart=new GraphicsPath()) {
                    heart.AddBezier(0,-5,-7,-15,-18,-5,-10,4);
                    heart.AddBezier(-10,4,-7,7,-3,10,0,12);
                    heart.AddBezier(0,12,3,10,7,7,10,4);
                    heart.AddBezier(10,4,18,-5,7,-15,0,-5);
                    heart.CloseFigure();
                    g.FillPath(ink,heart);
                }
                return;
            }

            // Two solid arrows signal opposing sides in a debate.
            Point[] arrow={new Point(-11,-7),new Point(3,-7),new Point(3,-11),
                new Point(12,-5),new Point(3,1),new Point(3,-3),new Point(-11,-3)};
            g.FillPolygon(ink,arrow);
            var turn=g.Save();
            g.RotateTransform(180);
            g.FillPolygon(ink,arrow);
            g.Restore(turn);
        }

        private int Hit(Point point)
        {
            float dxHub=point.X-Width*.5f, dyHub=point.Y-Height*.5f;
            if(WithinHub(dxHub,dyHub)) return -1;
            for(int i=0; i<Count; i++) {
                RectangleF circle=circles[i];
                float r=circle.Width/2;
                float dx=point.X-(circle.X+r), dy=point.Y-(circle.Y+r);
                if(r>0 && dx*dx+dy*dy<=r*r) return i;
            }
            return -1;
        }

        protected override CreateParams CreateParams {
            get {
                var parameters=base.CreateParams;
                parameters.ExStyle|=0x08080000; // WS_EX_NOACTIVATE | WS_EX_LAYERED
                return parameters;
            }
        }

        protected override void WndProc(ref Message message)
        {
            if(message.Msg==0x21) {
                message.Result=new IntPtr(3); // MA_NOACTIVATE
                return;
            }
            if(message.Msg==0x84) {
                long packed=message.LParam.ToInt64();
                var point=PointToClient(new Point(unchecked((short)packed),unchecked((short)(packed>>16))));
                message.Result=exiting || Hit(point)<0 ? new IntPtr(-1) : new IntPtr(1);
                return;
            }
            base.WndProc(ref message);
        }

        // The desktop composites this premultiplied surface directly so the area
        // between circles can stay click-through without a rectangular color key.
        private bool CreateSurface()
        {
            dc=CreateCompatibleDC(IntPtr.Zero);
            if(dc==IntPtr.Zero) return false;
            var info=new BitmapInfo { Size=40, Width=Width, Height=-Height, Planes=1, Bits=32 };
            IntPtr buffer;
            dib=CreateDIBSection(dc,ref info,0,out buffer,IntPtr.Zero,0);
            if(dib==IntPtr.Zero) return false;
            originalBitmap=SelectObject(dc,dib);
            if(originalBitmap==IntPtr.Zero) return false;
            pixels=new Bitmap(Width,Height,Width*4,PixelFormat.Format32bppPArgb,buffer);
            return true;
        }

        protected override AccessibleObject CreateAccessibilityInstance()
        {
            return new MenuAccessible(this);
        }

        private sealed class MenuAccessible : ControlAccessibleObject
        {
            private readonly ReplyModeMenu menu;
            public MenuAccessible(ReplyModeMenu menu) : base(menu) { this.menu=menu; }
            public override AccessibleRole Role { get { return AccessibleRole.MenuPopup; } }
            public override int GetChildCount() { return menu.ids.Length; }
            public override AccessibleObject GetChild(int index)
            {
                return index>=0 && index<menu.ids.Length ? new ModeAccessible(menu,this,index) : null;
            }
        }

        private sealed class ModeAccessible : AccessibleObject
        {
            private readonly ReplyModeMenu menu;
            private readonly AccessibleObject parent;
            private readonly int index;
            public ModeAccessible(ReplyModeMenu menu, AccessibleObject parent, int index)
            {
                this.menu=menu; this.parent=parent; this.index=index;
            }
            public override string Name { get { return menu.labels[index]; } }
            public override AccessibleObject Parent { get { return parent; } }
            public override AccessibleRole Role { get { return AccessibleRole.PushButton; } }
            public override AccessibleStates State {
                get {
                    if (menu.exiting) return AccessibleStates.Unavailable;
                    if (menu.ids[index]==menu.currentMode) return AccessibleStates.Checked;
                    return menu.hover==index ? AccessibleStates.HotTracked : AccessibleStates.None;
                }
            }
            public override string Description {
                get { return menu.ids[index]==menu.currentMode ? menu.L("当前模式","Current mode") : null; }
            }
            public override Rectangle Bounds {
                get { return menu.RectangleToScreen(Rectangle.Ceiling(menu.circles[menu.modeSlots[index]])); }
            }

        }

        protected override void Dispose(bool disposing)
        {
            if(disposing) {
                if(frameTimer!=null) frameTimer.Dispose();
                if(pixels!=null) { pixels.Dispose(); pixels=null; }
            }
            if(originalBitmap!=IntPtr.Zero) SelectObject(dc,originalBitmap);
            if(dib!=IntPtr.Zero) { DeleteObject(dib); dib=IntPtr.Zero; }
            if(dc!=IntPtr.Zero) { DeleteDC(dc); dc=IntPtr.Zero; }
            originalBitmap=IntPtr.Zero;
            base.Dispose(disposing);
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Blend { public byte Op, Flags, Alpha, Format; }
        [StructLayout(LayoutKind.Sequential)]
        private struct BitmapInfo
        {
            public int Size,Width,Height;
            public ushort Planes,Bits;
            public int Compression,ImageSize,XResolution,YResolution,ColorsUsed,ImportantColors;
        }

        [DllImport("user32.dll")] private static extern bool SystemParametersInfo(uint action,uint parameter,out int value,uint flags);
        [DllImport("user32.dll")] private static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr screen, ref Point origin,
            ref Size size, IntPtr sourceDc, ref Point source, uint key, ref Blend blend, uint flags);
        [DllImport("gdi32.dll")] private static extern IntPtr CreateCompatibleDC(IntPtr dc);
        [DllImport("gdi32.dll")] private static extern IntPtr CreateDIBSection(IntPtr dc, ref BitmapInfo info,
            uint usage,out IntPtr buffer,IntPtr section,uint offset);
        [DllImport("gdi32.dll")] private static extern IntPtr SelectObject(IntPtr dc,IntPtr value);
        [DllImport("gdi32.dll")] private static extern bool DeleteObject(IntPtr value);
        [DllImport("gdi32.dll")] private static extern bool DeleteDC(IntPtr dc);
    }
}
