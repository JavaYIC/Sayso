using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Speech.Synthesis;
using System.Windows.Forms;

namespace Shenggao.Native
{
    public sealed class SelectionTranslationOverlay : IDisposable
    {
        private readonly Form owner;
        private readonly Action<long> dismissed;
        private SelectionTranslationPanel panel;

        public SelectionTranslationOverlay(Form owner, Action<long> dismissed)
        {
            this.owner = owner;
            this.dismissed = dismissed;
        }

        private void OnUi(Action action)
        {
            if (owner.IsDisposed || !owner.IsHandleCreated) return;
            try {
                if (owner.InvokeRequired) owner.BeginInvoke(action);
                else action();
            } catch (InvalidOperationException) { }
        }

        public void Show(long token, bool english, bool dark, string source, string target,
                         Rectangle selection, int x, int y)
        {
            OnUi(delegate {
                ClosePanel();
                var point = new Point(x, y);
                var display = selection.IsEmpty ? Screen.FromPoint(point) : Screen.FromRectangle(selection);
                var created = new SelectionTranslationPanel(english, dark, display, selection, point, source, target);
                created.FormClosed += delegate {
                    if (panel == created) {
                        panel = null;
                        dismissed(token);
                    }
                };
                created.Token = token;
                panel = created;
                created.Show();
            });
        }

        public void Complete(long token, string result, string sourceLanguage, string target)
        {
            OnUi(delegate {
                if (panel != null && panel.Token == token) panel.Complete(result, sourceLanguage, target);
            });
        }

        public void Fail(long token, string message)
        {
            OnUi(delegate {
                if (panel != null && panel.Token == token) panel.Fail(message);
            });
        }

        private void ClosePanel()
        {
            var current = panel;
            panel = null;
            if (current != null) current.Close();
        }

        public void Hide() { OnUi(ClosePanel); }
        public void Dispose() { Hide(); }
    }

    internal sealed class SelectionTranslationPanel : FloatForm
    {
        private enum Placement { Below, Above, Right, Left, Fit }
        private readonly Rectangle work, anchor;
        private readonly Placement placement;
        private readonly int popupWidth, heightLimit;
        private readonly Label route, translationLabel;
        private readonly Panel originalSurface;
        private readonly RichTextBox original, translation;
        private readonly SelectionButton speak, copy, close;
        private readonly Font labelFont, titleFont, readingFont, iconFont;
        private readonly Color wash;
        private readonly System.Windows.Forms.Timer dismissTimer;
        private SpeechSynthesizer synthesizer;
        private Prompt speech;
        private string sourceLanguage = "";
        private bool translated;
        private bool failed;

        internal long Token { get; set; }

        internal SelectionTranslationPanel(bool english, bool dark, Screen display, Rectangle selection,
                                           Point point, string source, string target) : base(english, dark, display)
        {
            Text = L("划词翻译", "Selection translation");
            wash = ColorTranslator.FromHtml(dark ? "#191919" : "#f9f9f9");
            labelFont = new Font(Font.FontFamily, Px(12), FontStyle.Regular, GraphicsUnit.Pixel);
            titleFont = new Font(Font.FontFamily, Px(14), FontStyle.Bold, GraphicsUnit.Pixel);
            readingFont = new Font(Font.FontFamily, Px(16), FontStyle.Regular, GraphicsUnit.Pixel);
            iconFont = new Font("Segoe MDL2 Assets", Px(13), FontStyle.Regular, GraphicsUnit.Pixel);
            work = Rectangle.Inflate(display.WorkingArea, -Px(8), -Px(8));
            anchor = selection.IsEmpty ? new Rectangle(point, new Size(1, 1)) : selection;
            popupWidth = Math.Min(Px(454), work.Width);
            placement = ChoosePlacement();
            int available = work.Height;
            if (placement == Placement.Below) available = work.Bottom - anchor.Bottom - Px(8);
            if (placement == Placement.Above) available = anchor.Top - work.Top - Px(8);
            heightLimit = Math.Min(Px(500), available);

            route = Caption("", titleFont, Ink);
            translationLabel = Caption(L("译文", "Translation"), labelFont, Muted);
            close = ActionButton("\uE711", "", false, L("关闭", "Close"));
            close.Click += delegate { Close(); };
            speak = ActionButton("\uE768", L("发音", "Read"), true, L("朗读原文", "Read original"));
            speak.Click += delegate { ToggleSpeech(); };
            speak.Enabled = false;
            copy = ActionButton("\uE8C8", L("复制译文", "Copy"), false, L("复制译文", "Copy translation"));
            copy.Click += delegate {
                try {
                    Clipboard.SetText(translation.Text);
                    copy.Text = L("已复制", "Copied");
                } catch (ExternalException) {
                    copy.Text = L("请重试", "Try again");
                }
            };
            copy.Enabled = false;
            originalSurface = new Panel { BackColor = wash, Visible = source.Length != 0 };
            original = ReadingBox(Font, wash, Muted, L("原文", "Original"));
            original.Text = source;
            originalSurface.Controls.Add(original);
            translation = ReadingBox(readingFont, Surface, Muted, L("译文", "Translation"));
            translation.Text = L("正在翻译…", "Translating…");
            Controls.AddRange(new Control[] { route, close, speak, originalSurface, translationLabel, copy, translation });
            dismissTimer = new System.Windows.Forms.Timer { Interval = 2800 };
            dismissTimer.Tick += delegate { Close(); };
            SetRoute(target);
            LayoutContent();
        }

        private Placement ChoosePlacement()
        {
            int below = work.Bottom - anchor.Bottom - Px(8);
            int above = anchor.Top - work.Top - Px(8);
            if (below >= Px(365)) return Placement.Below;
            if (above >= Px(365)) return Placement.Above;
            if (work.Right - anchor.Right >= popupWidth + Px(8)) return Placement.Right;
            if (anchor.Left - work.Left >= popupWidth + Px(8)) return Placement.Left;
            if (Math.Max(below, above) >= Px(220)) return below >= above ? Placement.Below : Placement.Above;
            return Placement.Fit;
        }

        private static int Clamp(int value, int min, int max) { return Math.Max(min, Math.Min(max, value)); }

        private Label Caption(string text, Font font, Color color)
        {
            return new Label {
                Text = text, Font = font, ForeColor = color, AutoEllipsis = true,
                TextAlign = ContentAlignment.MiddleLeft, UseMnemonic = false
            };
        }

        private static RichTextBox ReadingBox(Font font, Color surface, Color ink, string label)
        {
            return new RichTextBox {
                ReadOnly = true, BorderStyle = BorderStyle.None, Font = font, BackColor = surface, ForeColor = ink,
                DetectUrls = false, WordWrap = true, AccessibleName = label, ScrollBars = RichTextBoxScrollBars.Vertical
            };
        }

        private SelectionButton ActionButton(string glyph, string label, bool tinted, string accessible)
        {
            return new SelectionButton(this, glyph, iconFont, labelFont, tinted) {
                Text = label, AccessibleName = accessible, AccessibleRole = AccessibleRole.PushButton,
                Margin = Padding.Empty, Cursor = Cursors.Hand
            };
        }

        private void SetRoute(string target)
        {
            if (original.TextLength == 0) { route.Text = Text; return; }
            string sourceName = L("原文", "Original");
            if (!string.IsNullOrEmpty(sourceLanguage) && sourceLanguage != "und") {
                try {
                    var locale = CultureInfo.GetCultureInfo(sourceLanguage);
                    sourceName = English ? locale.EnglishName :
                        (locale.TwoLetterISOLanguageName == "en" ? "英语" : locale.NativeName);
                } catch (CultureNotFoundException) { }
            }
            route.Text = sourceName + "  →  " + target;
        }

        private int ContentHeight(RichTextBox box, int width)
        {
            if (box.TextLength == 0) return 0;
            var size = TextRenderer.MeasureText(box.Text, box.Font,
                new Size(Math.Max(Px(32), width - Px(15)), int.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.TextBoxControl | TextFormatFlags.NoPrefix);
            return Math.Max(Px(23), size.Height + Px(6));
        }

        private void LayoutContent()
        {
            int inset = Px(16), header = Px(42), resultHeader = Px(30);
            int contentWidth = popupWidth - 2 * inset;
            bool showOriginal = original.TextLength != 0;
            bool compactFailure = failed && !showOriginal;
            int sourceWanted = ContentHeight(original, contentWidth);
            int resultWanted = ContentHeight(translation, contentWidth);
            int fixedHeight = header + Px(20) + (showOriginal ? Px(16) : 0) + (compactFailure ? 0 : resultHeader);
            int room = Math.Max(Px(48), heightLimit - fixedHeight);
            int sourceHeight = showOriginal ? Math.Min(sourceWanted, Math.Min(Px(165), room / 2)) : 0;
            int resultHeight = Math.Min(resultWanted, room - sourceHeight);
            int sourceArea = sourceHeight == 0 ? 0 : sourceHeight + Px(16);
            int height = fixedHeight + sourceHeight + resultHeight;
            int x = anchor.Left, y = anchor.Bottom + Px(8);
            if (placement == Placement.Above) y = anchor.Top - Px(8) - height;
            if (placement == Placement.Left) x = anchor.Left - Px(8) - popupWidth;
            if (placement == Placement.Right) x = anchor.Right + Px(8);
            if (placement == Placement.Left || placement == Placement.Right) y = anchor.Top;
            if (placement == Placement.Fit) y = anchor.Top + Px(14);
            x = Clamp(x, work.Left, work.Right - popupWidth);
            y = Clamp(y, work.Top, work.Bottom - height);
            SuspendLayout();
            Bounds = new Rectangle(x, y, popupWidth, height);
            close.Bounds = new Rectangle(popupWidth - Px(37), Px(7), Px(27), Px(27));
            speak.Bounds = new Rectangle(popupWidth - Px(130), Px(7), Px(89), Px(27));
            speak.Visible = showOriginal;
            route.Bounds = new Rectangle(inset, 1, popupWidth - Px(showOriginal ? 153 : 55), header - 2);
            originalSurface.Bounds = new Rectangle(1, header, popupWidth - 2, sourceArea);
            original.Bounds = new Rectangle(inset - 1, Px(8), contentWidth, sourceHeight);
            original.ScrollBars = sourceWanted > sourceHeight ? RichTextBoxScrollBars.Vertical : RichTextBoxScrollBars.None;
            int resultTop = header + sourceArea;
            translationLabel.Visible = !compactFailure;
            translationLabel.Bounds = new Rectangle(inset, resultTop + Px(4), Px(150), resultHeader);
            copy.Bounds = new Rectangle(popupWidth - Px(104), resultTop + Px(6), Px(91), Px(26));
            copy.Visible = translated;
            translation.Bounds = new Rectangle(inset, resultTop + (compactFailure ? Px(10) : resultHeader + Px(5)),
                contentWidth, resultHeight);
            translation.ScrollBars = resultWanted > resultHeight ? RichTextBoxScrollBars.Vertical : RichTextBoxScrollBars.None;
            ResumeLayout(false);
            Round(14);
            Invalidate();
        }

        internal void Complete(string result, string language, string target)
        {
            sourceLanguage = language;
            translated = true;
            translation.ForeColor = Ink;
            translation.Text = result;
            translation.Select(0, 0);
            speak.Enabled = original.TextLength != 0;
            copy.Enabled = true;
            SetRoute(target);
            LayoutContent();
        }

        internal void Fail(string message)
        {
            failed = true;
            translation.Text = message;
            LayoutContent();
            if (original.TextLength == 0) dismissTimer.Start();
        }

        private void ToggleSpeech()
        {
            if (speech != null) {
                speech = null;
                synthesizer.SpeakAsyncCancelAll();
                SetSpeechButton(false);
                return;
            }
            try {
                if (synthesizer == null) {
                    synthesizer = new SpeechSynthesizer();
                    synthesizer.SpeakCompleted += SpeechCompleted;
                }
                CultureInfo culture;
                try { culture = CultureInfo.GetCultureInfo(sourceLanguage); }
                catch (CultureNotFoundException) { culture = null; }
                InstalledVoice voice = null;
                if (culture != null && culture.TwoLetterISOLanguageName != "iv") {
                    foreach (var available in synthesizer.GetInstalledVoices()) {
                        if (!available.Enabled) continue;
                        var candidate = available.VoiceInfo.Culture;
                        if (candidate.Name == culture.Name) { voice = available; break; }
                        if (voice == null && candidate.TwoLetterISOLanguageName == culture.TwoLetterISOLanguageName)
                            voice = available;
                    }
                }
                if (voice == null) {
                    speak.Text = L("暂无发音", "No voice");
                    return;
                }
                synthesizer.SelectVoice(voice.VoiceInfo.Name);
                speech = synthesizer.SpeakAsync(original.Text);
                SetSpeechButton(true);
            } catch (InvalidOperationException) {
                speech = null;
                speak.Text = L("发音失败", "Read failed");
            }
        }

        private void SpeechCompleted(object sender, SpeakCompletedEventArgs args)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try {
                BeginInvoke(new Action(delegate {
                    if (speech != args.Prompt) return;
                    speech = null;
                    SetSpeechButton(false);
                }));
            } catch (InvalidOperationException) { }
        }

        private void SetSpeechButton(bool playing)
        {
            speak.Glyph = playing ? "\uE71A" : "\uE768";
            speak.Text = playing ? L("停止", "Stop") : L("发音", "Read");
            speak.AccessibleName = playing ? L("停止发音", "Stop reading") : L("朗读原文", "Read original");
        }

        protected override bool ProcessCmdKey(ref Message message, Keys key)
        {
            if (key == Keys.Escape) { Close(); return true; }
            return base.ProcessCmdKey(ref message, key);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            using (var line = new Pen(BorderColor, ScaleUnit * .5f)) {
                e.Graphics.DrawRectangle(line, 0, 0, Width - 1, Height - 1);
                int header = Px(42);
                e.Graphics.DrawLine(line, 0, header, Width, header);
                if (originalSurface.Visible)
                    e.Graphics.DrawLine(line, 0, originalSurface.Bottom, Width, originalSurface.Bottom);
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) {
                dismissTimer.Dispose();
                if (synthesizer != null) {
                    synthesizer.SpeakCompleted -= SpeechCompleted;
                    if (speech != null) synthesizer.SpeakAsyncCancelAll();
                    synthesizer.Dispose();
                    synthesizer = null;
                }
            }
            base.Dispose(disposing);
            if (disposing) {
                labelFont.Dispose();
                titleFont.Dispose();
                readingFont.Dispose();
                iconFont.Dispose();
            }
        }
    }

    internal sealed class SelectionButton : Button
    {
        private readonly FloatForm owner;
        private readonly Font iconFont, textFont;
        private readonly bool tinted;
        private bool hovered, pressed;
        internal string Glyph { get; set; }

        internal SelectionButton(FloatForm owner, string glyph, Font iconFont, Font textFont, bool tinted)
        {
            this.owner = owner;
            this.iconFont = iconFont;
            this.textFont = textFont;
            this.tinted = tinted;
            Glyph = glyph;
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            UseVisualStyleBackColor = false;
            BackColor = owner.Surface;
            TabStop = true;
        }

        protected override void OnMouseEnter(EventArgs e) { hovered = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hovered = false; pressed = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { pressed = true; Invalidate(); base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { pressed = false; Invalidate(); base.OnMouseUp(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(BackColor);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            Color fill = (Enabled && (hovered || pressed)) ? owner.BorderColor : owner.ButtonFill;
            if (tinted || hovered || Focused) {
                using (var path = new GraphicsPath())
                using (var brush = new SolidBrush(fill)) {
                    int d = owner.Px(12);
                    path.AddArc(0, 0, d, d, 180, 90);
                    path.AddArc(Width - d - 1, 0, d, d, 270, 90);
                    path.AddArc(Width - d - 1, Height - d - 1, d, d, 0, 90);
                    path.AddArc(0, Height - d - 1, d, d, 90, 90);
                    path.CloseFigure();
                    e.Graphics.FillPath(brush, path);
                    if (Focused) {
                        using (var pen = new Pen(owner.Muted, .5f * owner.ScaleUnit)) e.Graphics.DrawPath(pen, path);
                    }
                }
            }
            Color ink = Enabled ? owner.Ink : owner.Muted;
            var align = TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix;
            if (string.IsNullOrEmpty(Text)) {
                TextRenderer.DrawText(e.Graphics, Glyph, iconFont, ClientRectangle, ink, align);
                return;
            }
            int tw = TextRenderer.MeasureText(Text, textFont, Size.Empty, TextFormatFlags.NoPadding).Width;
            int iconWidth = owner.Px(14), gap = owner.Px(4);
            int x = Math.Max(0, (Width - iconWidth - gap - tw) / 2);
            TextRenderer.DrawText(e.Graphics, Glyph, iconFont, new Rectangle(x, 0, iconWidth, Height), ink, align);
            TextRenderer.DrawText(e.Graphics, Text, textFont, new Rectangle(x + iconWidth + gap, 0,
                Width - x - iconWidth - gap, Height), ink,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix);
        }
    }
}
