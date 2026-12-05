using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Automation.Text;

namespace Shenggao.Native
{
    public sealed class SelectedTextResult
    {
        internal SelectedTextResult(IntPtr window, string text, Rectangle bounds, bool tooLong)
        {
            Window = window.ToInt64();
            Text = text;
            Bounds = bounds;
            TooLong = tooLong;
        }

        public long Window { get; private set; }
        public string Text { get; private set; }
        public Rectangle Bounds { get; private set; }
        public bool TooLong { get; private set; }
    }

    public static class SelectedText
    {
        private const int MaxCharacters = 8000;
        private const int MaxClassicEditPrefix = 131072;
        private const uint EditMessageFlags = 0x22;  // SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT
        private const uint EditMessageTimeout = 120;
        private static int automationBusy;
        private static int clipboardBusy;

        public static SelectedTextResult Capture(long expectedHwnd, int anchorX, int anchorY)
        {
            var window = new IntPtr(expectedHwnd);
            IntPtr active, focus;
            if (window == IntPtr.Zero || !FocusedInput.TryFocus(out active, out focus, true) ||
                window != active || NativePassword(focus))
                return null;

            var access = new AutomationRead();
            var anchor = new Point(anchorX, anchorY);
            if (Interlocked.CompareExchange(ref automationBusy, 1, 0) == 0) {
                var worker = new Thread(delegate() {
                    try { ReadAutomation(window, focus, anchor, access); }
                    catch (Exception) { }  // UIA providers can disappear between calls.
                    finally { Interlocked.Exchange(ref automationBusy, 0); }
                }) { IsBackground = true, Name = "Sayso selection accessibility" };
                worker.SetApartmentState(ApartmentState.MTA);
                worker.Start();
                if (worker.Join(550)) {
                    if (access.IsPassword)
                        return null;
                    if (access.Selection != null)
                        return SameFocus(window, focus) ? access.Selection : null;
                    // Editors may copy a whole line on Ctrl+C with only a
                    // caret. A successful selection provider can rule that out.
                    if (access.ConfirmedEmpty)
                        return SameFocus(window, focus) ? new SelectedTextResult(window, "", Rectangle.Empty, false) : null;
                }
            }

            var classic = ReadClassicEdit(window, focus);
            if (classic != null)
                return access.IsPassword ? null : classic;

            // Protected native controls are rejected even if the accessibility provider timed out.
            if (access.IsPassword || NativePassword(focus) || !SameFocus(window, focus) ||
                Interlocked.CompareExchange(ref clipboardBusy, 1, 0) != 0)
                return null;
            SelectedTextResult result = null;
            var clipboard = new Thread(delegate() {
                try { result = CopySelection(window, focus); }
                catch (Exception) { }  // Clipboard owners and source windows may close at any time.
                finally { Interlocked.Exchange(ref clipboardBusy, 0); }
            }) { IsBackground = true, Name = "Sayso selection clipboard" };
            clipboard.SetApartmentState(ApartmentState.STA);
            clipboard.Start();
            if (!clipboard.Join(1750) || access.IsPassword || NativePassword(focus) || !SameFocus(window, focus))
                return null;
            // Distinguish an empty selection in the same control from a
            // rejected capture, so a delayed probe cannot start recording elsewhere.
            return result ?? new SelectedTextResult(window, "", Rectangle.Empty, false);
        }

        private sealed class AutomationRead
        {
            internal SelectedTextResult Selection;
            internal bool ConfirmedEmpty;
            internal volatile bool IsPassword;
        }

        private static void ReadAutomation(IntPtr window, IntPtr focus, Point anchor, AutomationRead result)
        {
            var focused = AutomationElement.FocusedElement;
            ReadProviders(window, focus, focused, result);
            if (result.Selection != null || result.IsPassword || !SameFocus(window, focus))
                return;
            // Some web views leave keyboard focus on a host pane while the
            // selected DOM text is exposed by the document under the pointer.
            if (focused != null && focused.Current.ControlType == ControlType.Edit)
                return;
            if (GetAncestor(WindowFromPhysicalPoint(anchor), 2) == window) {
                var hit = AutomationElement.FromPoint(new System.Windows.Point(anchor.X, anchor.Y));
                if (!Object.Equals(hit, focused))
                    ReadProviders(window, focus, hit, result);
            }
        }

        private static void ReadProviders(IntPtr window, IntPtr focus, AutomationElement element, AutomationRead result)
        {
            for (int depth = 0; element != null && depth < 9 && SameFocus(window, focus); depth++) {
                var properties = element.Current;
                if (properties.IsPassword) {
                    result.IsPassword = true;
                    return;
                }
                if (properties.ControlType == ControlType.Window)
                    return;
                object provider;
                if (element.TryGetCurrentPattern(TextPattern.Pattern, out provider)) {
                    var textProvider = (TextPattern)provider;
                    bool hasRange;
                    result.Selection = ReadRanges(window, textProvider, out hasRange);
                    if (result.Selection != null)
                        return;
                    if (properties.ControlType == ControlType.Edit || properties.ControlType == ControlType.Document) {
                        if (!hasRange && textProvider.SupportedTextSelection != SupportedTextSelection.None)
                            result.ConfirmedEmpty = true;
                        return;
                    }
                }
                element = TreeWalker.ControlViewWalker.GetParent(element);
            }
        }

        private static SelectedTextResult ReadRanges(IntPtr window, TextPattern provider, out bool hasRange)
        {
            var contents = new StringBuilder();
            var bounds = Rectangle.Empty;
            hasRange = false;
            foreach (var range in provider.GetSelection() ?? new TextPatternRange[0]) {
                if (range.CompareEndpoints(TextPatternRangeEndpoint.Start, range, TextPatternRangeEndpoint.End) == 0)
                    continue;
                hasRange = true;
                var text = range.GetText(MaxCharacters + 1);
                if (String.IsNullOrWhiteSpace(text))
                    continue;
                if (contents.Length > 0)
                    contents.AppendLine();
                contents.Append(text);
                if (contents.Length > MaxCharacters)
                    return new SelectedTextResult(window, "", bounds, true);
                // Providers expose a rectangle per visible line, rather than the entire control.
                foreach (var rect in range.GetBoundingRectangles()) {
                    if (rect.IsEmpty || rect.Width <= 0 || rect.Height <= 0 ||
                        Math.Abs(rect.X) > 1000000 || Math.Abs(rect.Y) > 1000000 ||
                        rect.Width > 1000000 || rect.Height > 1000000)
                        continue;
                    var line = Rectangle.FromLTRB((int)Math.Floor(rect.Left), (int)Math.Floor(rect.Top),
                        (int)Math.Ceiling(rect.Right), (int)Math.Ceiling(rect.Bottom));
                    bounds = bounds.IsEmpty ? line : Rectangle.Union(bounds, line);
                }
            }
            return contents.Length == 0 ? null : new SelectedTextResult(window, contents.ToString(), bounds, false);
        }

        private static SelectedTextResult CopySelection(IntPtr window, IntPtr focus)
        {
            // A programmatic Ctrl+C still reaches the system clipboard. Skip it when
            // Windows can retain or sync clipboard history; UIA is unaffected.
            if (!ClipboardStaysLocal() || !WaitForRelease(window, focus))
                return null;
            var owner = CreateWindowEx(0, "Static", "", 0, 0, 0, 0, 0, new IntPtr(-3),
                IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            if (owner == IntPtr.Zero)
                return null;

            var saved = new List<ClipboardPart>();
            try {
                if (!OpenClipboard(owner))
                    return null;
                uint initialSequence;
                try {
                    if (!SnapshotClipboard(saved))
                        return null;
                    initialSequence = GetClipboardSequenceNumber();
                } finally { CloseClipboard(); }

                if (!SameFocus(window, focus) || KeysDown() || initialSequence != GetClipboardSequenceNumber())
                    return null;
                var keys = new[] { Key(0x11, false), Key(0x43, false), Key(0x43, true), Key(0x11, true) };
                uint sent = SendInput(4, keys, Marshal.SizeOf(typeof(Input)));
                if (sent != 4) {
                    // Remove any modifier that was accepted in a partial send.
                    if (sent > 0)
                        SendInput(2, new[] { Key(0x43, true), Key(0x11, true) }, Marshal.SizeOf(typeof(Input)));
                    return null;
                }

                uint sourceProcess;
                GetWindowThreadProcessId(window, out sourceProcess);
                var wait = Stopwatch.StartNew();
                while (wait.ElapsedMilliseconds < 650) {
                    if (GetClipboardSequenceNumber() != initialSequence && OpenClipboard(owner)) {
                        try {
                            uint writer;
                            GetWindowThreadProcessId(GetClipboardOwner(), out writer);
                            if (writer == 0 || writer != sourceProcess)
                                return null;
                            var text = ReadUnicode();
                            if (!RestoreClipboard(saved) || !SameFocus(window, focus) ||
                                String.IsNullOrWhiteSpace(text))
                                return null;
                            bool tooLong = text.Length > MaxCharacters;
                            return new SelectedTextResult(window, tooLong ? "" : text, Rectangle.Empty, tooLong);
                        } finally { CloseClipboard(); }
                    }
                    Thread.Sleep(15);
                }
                return null;
            } finally {
                foreach (var part in saved)
                    part.Free();
                DestroyWindow(owner);
            }
        }

        private static bool ClipboardStaysLocal()
        {
            try {
                var type = Type.GetType("Windows.ApplicationModel.DataTransfer.Clipboard, Windows, ContentType=WindowsRuntime");
                return type != null &&
                    !(bool)type.GetMethod("IsHistoryEnabled").Invoke(null, null) &&
                    !(bool)type.GetMethod("IsRoamingEnabled").Invoke(null, null);
            } catch (Exception) { return false; }
        }

        private static bool WaitForRelease(IntPtr window, IntPtr focus)
        {
            var wait = Stopwatch.StartNew();
            while (SameFocus(window, focus)) {
                if (!KeysDown())
                    return true;
                if (wait.ElapsedMilliseconds >= 750)
                    return false;
                Thread.Sleep(15);
            }
            return false;
        }

        private static bool KeysDown()
        {
            // Includes the configurable shortcut's letter, not just modifiers.
            for (int key = 8; key <= 254; key++)
                if (GetAsyncKeyState(key) < 0)
                    return true;
            return false;
        }

        private static bool SameFocus(IntPtr window, IntPtr focus)
        {
            IntPtr active, current;
            return FocusedInput.TryFocus(out active, out current, true) && active == window && current == focus;
        }

        private static bool NativePassword(IntPtr focus)
        {
            var type = ControlClass(focus).ToLowerInvariant();
            return (type == "edit" || type.StartsWith("richedit") || type.StartsWith("windowsforms10.edit.")) &&
                (GetWindowLong(focus, -16) & 0x20) != 0;
        }

        private static string ControlClass(IntPtr focus)
        {
            var name = new StringBuilder(128);
            GetClassName(focus, name, name.Capacity);
            return name.ToString();
        }

        private static SelectedTextResult ReadClassicEdit(IntPtr window, IntPtr focus)
        {
            if (!SameFocus(window, focus) || !IsWindowUnicode(focus) ||
                !String.Equals(ControlClass(focus), "Edit", StringComparison.OrdinalIgnoreCase) ||
                !UnmaskedEdit(focus))
                return null;
            int start, end;
            if (!ReadEditRange(focus, out start, out end) || start < 0 || start > end)
                return null;
            if (start == end)
                return SameFocus(window, focus) ? new SelectedTextResult(window, "", Rectangle.Empty, false) : null;
            if (end - start > MaxCharacters)
                return SameFocus(window, focus) ? new SelectedTextResult(window, "", Rectangle.Empty, true) : null;
            if (end > MaxClassicEditPrefix || !SameFocus(window, focus))
                return null;

            // WM_GETTEXT only reads up to the selected end. Materialize only the
            // selected slice as a managed string and never publish its prefix.
            var buffer = Marshal.AllocHGlobal((end + 1) * sizeof(char));
            try {
                IntPtr copied;
                if (SendEditMessage(focus, 0x0d, new IntPtr(end + 1), buffer,
                        EditMessageFlags, EditMessageTimeout, out copied) == IntPtr.Zero || copied.ToInt64() < end)
                    return null;
                int currentStart, currentEnd;
                if (!SameFocus(window, focus) || !UnmaskedEdit(focus) ||
                    !ReadEditRange(focus, out currentStart, out currentEnd) ||
                    start != currentStart || end != currentEnd || !SameFocus(window, focus))
                    return null;
                var selected = Marshal.PtrToStringUni(IntPtr.Add(buffer, start * sizeof(char)), end - start);
                return String.IsNullOrWhiteSpace(selected) ? null :
                    new SelectedTextResult(window, selected, Rectangle.Empty, false);
            } finally { Marshal.FreeHGlobal(buffer); }
        }

        private static bool UnmaskedEdit(IntPtr focus)
        {
            IntPtr mask;
            return !NativePassword(focus) &&
                SendEditMessage(focus, 0xd2, IntPtr.Zero, IntPtr.Zero,
                    EditMessageFlags, EditMessageTimeout, out mask) != IntPtr.Zero && mask == IntPtr.Zero;
        }

        private static bool ReadEditRange(IntPtr focus, out int start, out int end)
        {
            IntPtr ignored;
            return SendEditRange(focus, 0xb0, out start, out end, EditMessageFlags, EditMessageTimeout,
                out ignored) != IntPtr.Zero;
        }

        private sealed class ClipboardPart
        {
            internal uint Format;
            internal IntPtr Handle;
            internal bool IsGdi;

            internal void Free()
            {
                if (Handle == IntPtr.Zero)
                    return;
                if (IsGdi)
                    DeleteObject(Handle);
                else
                    GlobalFree(Handle);
            }
        }

        private static bool SnapshotClipboard(List<ClipboardPart> saved)
        {
            ulong total = 0;
            uint format = 0;
            for (;;) {
                SetLastError(0);
                format = EnumClipboardFormats(format);
                if (format == 0)
                    return Marshal.GetLastWin32Error() == 0;
                // Owner-display, metafiles and opaque private GDI data cannot be
                // round-tripped by this snapshot. Leave the clipboard alone.
                if (saved.Count >= 64 || format == 3 || format == 14 || format == 0x80 ||
                    format == 0x83 || format == 0x8e || (format >= 0x200 && format <= 0x3ff))
                    return false;
                var handle = GetClipboardData(format);
                if (handle == IntPtr.Zero)
                    return false;
                bool gdi = format == 2 || format == 9 || format == 0x82;
                if (!gdi) {
                    ulong size = GlobalSize(handle).ToUInt64();
                    if (size == 0 || size > 32 * 1024 * 1024)
                        return false;
                    total += size;
                    if (total > 64 * 1024 * 1024)
                        return false;
                }
                uint duplicateFormat = format == 0x82 ? 2u : format;
                var duplicate = OleDuplicateData(handle, (ushort)duplicateFormat, 2);
                if (duplicate == IntPtr.Zero || duplicate == handle)
                    return false;
                saved.Add(new ClipboardPart { Format = format, Handle = duplicate, IsGdi = gdi });
            }
        }

        private static string ReadUnicode()
        {
            var handle = GetClipboardData(13);
            if (handle == IntPtr.Zero)
                return null;
            int length = (int)Math.Min(GlobalSize(handle).ToUInt64() / 2, MaxCharacters + 1ul);
            if (length == 0)
                return null;
            var pointer = GlobalLock(handle);
            if (pointer == IntPtr.Zero)
                return null;
            try {
                int end = 0;
                while (end < length && Marshal.ReadInt16(pointer, end * 2) != 0)
                    end++;
                return Marshal.PtrToStringUni(pointer, end);
            } finally { GlobalUnlock(handle); }
        }

        private static bool RestoreClipboard(List<ClipboardPart> saved)
        {
            if (!EmptyClipboard())
                return false;
            bool restored = true;
            foreach (var part in saved) {
                if (SetClipboardData(part.Format, part.Handle) != IntPtr.Zero)
                    part.Handle = IntPtr.Zero;
                else
                    restored = false;
            }
            return restored;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct Input { public uint Type; public InputUnion Value; }
        [StructLayout(LayoutKind.Explicit)]
        private struct InputUnion
        {
            [FieldOffset(0)] public KeyboardInput Keyboard;
            [FieldOffset(0)] public MouseInput Mouse;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct KeyboardInput { public ushort Key, Scan; public uint Flags, Time; public UIntPtr Extra; }
        [StructLayout(LayoutKind.Sequential)]
        private struct MouseInput { public int X, Y; public uint Data, Flags, Time; public UIntPtr Extra; }

        private static Input Key(ushort key, bool up)
        {
            return new Input { Type = 1, Value = new InputUnion {
                Keyboard = new KeyboardInput { Key = key, Flags = up ? 2u : 0u }
            }};
        }

        [DllImport("user32")] private static extern short GetAsyncKeyState(int key);
        [DllImport("user32")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
        [DllImport("user32")] private static extern IntPtr WindowFromPhysicalPoint(Point point);
        [DllImport("user32")] private static extern IntPtr GetAncestor(IntPtr window, uint kind);
        [DllImport("user32", CharSet = CharSet.Unicode)] private static extern int GetClassName(IntPtr window, StringBuilder name, int count);
        [DllImport("user32", EntryPoint = "GetWindowLongW")] private static extern int GetWindowLong(IntPtr window, int type);
        [DllImport("user32")] private static extern bool IsWindowUnicode(IntPtr window);
        [DllImport("user32", EntryPoint = "SendMessageTimeoutW")]
        private static extern IntPtr SendEditMessage(IntPtr window, uint message, IntPtr a, IntPtr b,
            uint flags, uint milliseconds, out IntPtr result);
        [DllImport("user32", EntryPoint = "SendMessageTimeoutW")]
        private static extern IntPtr SendEditRange(IntPtr window, uint message, out int start, out int end,
            uint flags, uint milliseconds, out IntPtr result);
        [DllImport("user32")] private static extern uint SendInput(uint count, [In] Input[] events, int size);
        [DllImport("user32", CharSet = CharSet.Unicode)] private static extern IntPtr CreateWindowEx(uint extended, string type,
            string title, uint style, int x, int y, int width, int height, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
        [DllImport("user32")] private static extern bool DestroyWindow(IntPtr window);
        [DllImport("user32")] private static extern IntPtr GetClipboardOwner();
        [DllImport("user32")] private static extern uint GetClipboardSequenceNumber();
        [DllImport("user32")] private static extern bool OpenClipboard(IntPtr owner);
        [DllImport("user32")] private static extern bool CloseClipboard();
        [DllImport("user32")] private static extern bool EmptyClipboard();
        [DllImport("user32", SetLastError = true)] private static extern uint EnumClipboardFormats(uint last);
        [DllImport("user32")] private static extern IntPtr GetClipboardData(uint format);
        [DllImport("user32")] private static extern IntPtr SetClipboardData(uint format, IntPtr data);
        [DllImport("kernel32")] private static extern void SetLastError(uint error);
        [DllImport("kernel32")] private static extern UIntPtr GlobalSize(IntPtr handle);
        [DllImport("kernel32")] private static extern IntPtr GlobalLock(IntPtr handle);
        [DllImport("kernel32")] private static extern bool GlobalUnlock(IntPtr handle);
        [DllImport("kernel32")] private static extern IntPtr GlobalFree(IntPtr handle);
        [DllImport("ole32")] private static extern IntPtr OleDuplicateData(IntPtr handle, ushort format, uint flags);
        [DllImport("gdi32")] private static extern bool DeleteObject(IntPtr handle);
    }
}
