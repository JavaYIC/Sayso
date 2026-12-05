using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

namespace Shenggao.Native
{
    internal sealed class ReplyModeConfirmation : FloatForm
    {
        private readonly Color checkBackground;
        private readonly Color checkInk;
        private readonly Timer dismissTimer;
        private const TextFormatFlags CaptionFlags =
            TextFormatFlags.SingleLine | TextFormatFlags.VerticalCenter |
            TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis;

        internal ReplyModeConfirmation(bool english, bool dark, Screen screen, Point hub, string mode)
            : base(english,dark,screen)
        {
            switch (mode) {
                case "normal": Text=L("已切换至正常模式","Normal mode selected"); break;
                case "romance": Text=L("已切换至恋爱模式","Romance mode selected"); break;
                case "debate": Text=L("已切换至对线模式","Debate mode selected"); break;
                default: throw new ArgumentOutOfRangeException("mode");
            }
            AccessibleName=Text;
            AccessibleRole=AccessibleRole.Alert;

            if (SystemInformation.HighContrast) {
                Surface=SystemColors.Window;
                Ink=BorderColor=SystemColors.WindowText;
                checkBackground=SystemColors.Highlight;
                checkInk=SystemColors.HighlightText;
                BackColor=Surface;
            } else {
                checkBackground=ColorTranslator.FromHtml(dark ? "#0d2d2a" : "#e0f8f3");
                checkInk=ColorTranslator.FromHtml(dark ? "#0bd8b6" : "#008573");
            }

            var area=screen.WorkingArea;
            int width=Math.Min(area.Width,Math.Max(Px(156),TextRenderer.MeasureText(Text,Font).Width+Px(56)));
            int height=Math.Min(Px(44),area.Height);
            int x=Math.Max(area.Left,Math.Min(hub.X-width/2,area.Right-width));
            int y=Math.Max(area.Top,Math.Min(hub.Y-height/2,area.Bottom-height));
            Bounds=new Rectangle(x,y,width,height);

            using (var path=Outline(new RectangleF(0,0,width,height))) Region=new Region(path);

            dismissTimer=new Timer { Interval=1050 };
            dismissTimer.Tick+=(sender,args)=>Close();
        }

        protected override CreateParams CreateParams {
            get {
                var parameters=base.CreateParams;
                parameters.ExStyle|=0x08000000; // WS_EX_NOACTIVATE
                return parameters;
            }
        }

        protected override void OnShown(EventArgs args)
        {
            base.OnShown(args);
            AccessibilityNotifyClients(AccessibleEvents.SystemAlert,-1);
            dismissTimer.Start();
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg==0x21) {
                message.Result=new IntPtr(3); // MA_NOACTIVATE
                return;
            }
            if (message.Msg==0x84) {
                message.Result=new IntPtr(-1); // HTTRANSPARENT
                return;
            }
            base.WndProc(ref message);
        }

        protected override void OnPaint(PaintEventArgs args)
        {
            var g=args.Graphics;
            g.SmoothingMode=SmoothingMode.AntiAlias;
            using (var path=Outline(new RectangleF(.5f,.5f,Width-1,Height-1)))
            using (var edge=new Pen(BorderColor,Math.Max(.75f,ScaleUnit)))
                g.DrawPath(edge,path);

            float badgeX=Px(26), badgeY=Height/2f, radius=Px(11);
            using (var fill=new SolidBrush(checkBackground))
                g.FillEllipse(fill,badgeX-radius,badgeY-radius,2*radius,2*radius);
            float unit=ScaleUnit;
            using (var check=new Pen(checkInk,1.8f*unit) { StartCap=LineCap.Round, EndCap=LineCap.Round, LineJoin=LineJoin.Round })
                g.DrawLines(check,new[] {
                    new PointF(badgeX-4*unit,badgeY),
                    new PointF(badgeX-unit,badgeY+3*unit),
                    new PointF(badgeX+4*unit,badgeY-3*unit)
                });

            int textStart=Px(46);
            TextRenderer.DrawText(g,Text,Font,new Rectangle(textStart,0,Math.Max(1,Width-textStart-Px(12)),Height),Ink,CaptionFlags);
        }

        private GraphicsPath Outline(RectangleF bounds)
        {
            var path=new GraphicsPath();
            float diameter=Math.Min(Px(26),Math.Min(bounds.Width,bounds.Height));
            path.AddArc(bounds.Left,bounds.Top,diameter,diameter,180,90);
            path.AddArc(bounds.Right-diameter,bounds.Top,diameter,diameter,270,90);
            path.AddArc(bounds.Right-diameter,bounds.Bottom-diameter,diameter,diameter,0,90);
            path.AddArc(bounds.Left,bounds.Bottom-diameter,diameter,diameter,90,90);
            path.CloseFigure();
            return path;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && dismissTimer!=null) dismissTimer.Dispose();
            base.Dispose(disposing);
        }
    }
}
