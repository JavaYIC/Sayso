using System;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Automation;
using System.Windows.Automation.Text;
using System.Windows.Forms;

namespace Shenggao.Native
{
    internal sealed class FocusedInput
    {
        internal IntPtr Foreground;
        internal IntPtr Focus;
        private int[] automationId;
        private bool nativeEdit;
        private bool browser;
        private static bool ChromiumWindow(IntPtr hwnd)
        {
            var name = new StringBuilder(128);
            GetClassName(hwnd,name,name.Capacity);
            return name.ToString().StartsWith("Chrome_",StringComparison.OrdinalIgnoreCase);
        }
        // Chromium exposes ARIA editors through MSAA even when its UIA text
        // provider supplies no selection or a mixed read-only attribute.
        [DllImport("oleacc.dll")]
        private static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint id, ref Guid iid,
            [MarshalAs(UnmanagedType.Interface)] out Accessibility.IAccessible root);
        private static bool FocusedWebText(IntPtr hwnd, out string value, bool readValue = false)
        {
            value = null;
            Guid iid = typeof(Accessibility.IAccessible).GUID;
            Accessibility.IAccessible node;
            if (AccessibleObjectFromWindow(hwnd,0xfffffffc,ref iid,out node)!=0 || node==null) return false;
            for (int depth=0; depth<24; depth++) {
                object focus=node.accFocus;
                if (focus==null) return false;
                var next=focus as Accessibility.IAccessible;
                if (next!=null && !Object.ReferenceEquals(next,node)) { node=next; continue; }
                object child=focus is int ? focus : 0;
                int state=Convert.ToInt32(node.get_accState(child));
                bool editable = Convert.ToInt32(node.get_accRole(child))==(int)AccessibleRole.Text &&
                    (state & (int)AccessibleStates.Focused)!=0 &&
                    (state & (int)(AccessibleStates.ReadOnly|AccessibleStates.Protected|AccessibleStates.Unavailable))==0;
                if (editable && readValue) value = node.get_accValue(child);
                return editable;
            }
            return false;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct GuiInfo {
            public int size, flags;
            public IntPtr active, focus, capture, menu, moveSize, caret;
            public System.Drawing.Rectangle caretRect;
        }
        [DllImport("user32")] internal static extern IntPtr GetForegroundWindow();
        [DllImport("user32")] private static extern bool SetForegroundWindow(IntPtr hwnd);
        [DllImport("user32")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
        [DllImport("user32")] private static extern bool GetGUIThreadInfo(uint thread, ref GuiInfo info);
        [DllImport("user32", CharSet = CharSet.Unicode)] private static extern int GetClassName(IntPtr w, StringBuilder s, int count);
        [DllImport("user32", EntryPoint = "GetWindowLongW")] private static extern int GetStyle(IntPtr w, int index);
        [DllImport("user32")] private static extern bool IsWindowEnabled(IntPtr w);
        [DllImport("user32")] private static extern IntPtr GetAncestor(IntPtr w, uint kind);
        [DllImport("user32", EntryPoint = "SendMessageTimeoutW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr SendEditText(IntPtr w, uint message, IntPtr undo, string text, uint flags, uint timeout, out IntPtr ignored);
        [DllImport("user32", EntryPoint = "SendMessageTimeoutW", SetLastError = true)]
        private static extern IntPtr GetPasswordChar(IntPtr w, uint message, IntPtr a, IntPtr b, uint flags, uint timeout, out IntPtr result);
        [DllImport("user32", EntryPoint = "SendMessageTimeoutW", SetLastError = true)]
        private static extern IntPtr SendEditRange(IntPtr w, uint message, out int start, out int end,
            uint flags, uint timeout, out IntPtr result);
        [DllImport("user32", EntryPoint = "SendMessageTimeoutW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr ReadEditText(IntPtr w, uint message, IntPtr capacity, StringBuilder text,
            uint flags, uint timeout, out IntPtr result);
        [DllImport("user32")] private static extern uint SendInput(uint count, [In] KeyInput[] input, int size);
        [DllImport("user32")] private static extern short GetAsyncKeyState(int key);
        // INPUT is a DWORD followed by an aligned union the size of MOUSEINPUT.
        [StructLayout(LayoutKind.Sequential)] private struct KeyInput { public uint type; public InputUnion value; }
        [StructLayout(LayoutKind.Explicit)] private struct InputUnion {
            [FieldOffset(0)] public KeyboardData keyboard;
            [FieldOffset(0)] public MouseData mouse;
        }
        [StructLayout(LayoutKind.Sequential)] private struct MouseData {
            public int x,y; public uint data,flags,time; public UIntPtr extra;
        }
        [StructLayout(LayoutKind.Sequential)] private struct KeyboardData {
            public ushort key, scan; public uint flags,time; public UIntPtr extra;
        }
        internal static bool TryFocus(out IntPtr window, out IntPtr focus, bool allowOwnWindow = false)
        {
            focus = IntPtr.Zero;
            window = GetForegroundWindow();
            if (window == IntPtr.Zero) return false;
            uint pid;
            uint thread = GetWindowThreadProcessId(window, out pid);
            if (thread == 0 || (!allowOwnWindow && pid == CurrentPid)) return false;
            GuiInfo info = new GuiInfo { size = Marshal.SizeOf(typeof(GuiInfo)) };
            if (!GetGUIThreadInfo(thread, ref info) || info.focus == IntPtr.Zero || info.menu != IntPtr.Zero) return false;
            focus = info.focus;
            return GetAncestor(focus, 2) == window && IsWindowEnabled(focus) && window == GetForegroundWindow();
        }
        private static readonly uint CurrentPid = (uint)Process.GetCurrentProcess().Id;

        internal static FocusedInput Capture()
        {
            IntPtr foreground, focus;
            if (!TryFocus(out foreground, out focus)) return null;
            var target = new FocusedInput { Foreground=foreground, Focus=focus };
            var cls = new StringBuilder(200);
            GetClassName(focus, cls, cls.Capacity);
            string name = cls.ToString().ToLowerInvariant();
            bool standard = name == "edit" || name.StartsWith("richedit") ||
                name.StartsWith("windowsforms10.edit.") || name.StartsWith("windowsforms10.richedit");
            if (standard) {
                // ES_PASSWORD and ES_READONLY; EM_GETPASSWORDCHAR also catches run-time masking.
                if ((GetStyle(focus, -16) & (0x20 | 0x800)) != 0) return null;
                IntPtr mask;
                if (GetPasswordChar(focus, 0xd2, IntPtr.Zero, IntPtr.Zero, 2, 180, out mask) == IntPtr.Zero || mask != IntPtr.Zero)
                    return null;
                target.nativeEdit = true;
                return target;
            }
            // Some Chromium, Electron and modern Notepad edits share a native HWND.
            // Distinguish their individual editable elements with accessibility runtime IDs.
            try {
                AutomationElement element = AutomationElement.FocusedElement;
                if (element == null) return null;
                var props = element.Current;
                if (!props.HasKeyboardFocus || !props.IsEnabled || props.IsPassword) return null;
                target.browser=ChromiumWindow(foreground) || ChromiumWindow(focus);
                bool editable=false;
                object provider;
                if (element.TryGetCurrentPattern(ValuePattern.Pattern, out provider)) {
                    if (((ValuePattern)provider).Current.IsReadOnly) return null;
                    editable=props.ControlType==ControlType.Edit || props.ControlType==ControlType.Document ||
                        props.ControlType==ControlType.ComboBox;
                } else if (element.TryGetCurrentPattern(TextPattern.Pattern, out provider)) {
                    var selections = ((TextPattern)provider).GetSelection();
                    var range=selections.Length==1 ? selections[0] : ((TextPattern)provider).DocumentRange;
                    object readOnly=range.GetAttributeValue(TextPattern.IsReadOnlyAttribute);
                    if (Object.Equals(readOnly,true)) return null;
                    editable=Object.Equals(readOnly,false) && (props.ControlType==ControlType.Edit ||
                        props.ControlType==ControlType.Document || props.ControlType==ControlType.ComboBox);
                }
                string ignoredValue;
                if (!editable && !(target.browser && FocusedWebText(focus, out ignoredValue))) return null;
                target.automationId = element.GetRuntimeId();
                if (target.automationId == null || target.automationId.Length == 0 || foreground != GetForegroundWindow()) return null;
                return target;
            } catch (Exception) { return null; }  // Provider disconnects/stale focus are expected.
        }
        internal bool Insert(string value, Func<bool> stillWanted=null)
        {
            if (String.IsNullOrEmpty(value) || value.Length > 32768 || value.IndexOf('\0') >= 0) return false;
            var current = Capture();
            if (current == null || current.Foreground != Foreground || current.Focus != Focus || current.nativeEdit != nativeEdit) return false;
            if (stillWanted!=null && !stillWanted()) return false;
            if (nativeEdit) {
                if ((value.Contains("\n") || value.Contains("\r")) && (GetStyle(Focus,-16)&4)==0) return false;
                IntPtr ignored;
                // Replace the current selection, retain everything else and leave Undo available.
                string normalized = value.Replace("\r\n", "\n").Replace("\r", "\n").Replace("\n", "\r\n");
                return SendEditText(Focus, 0xc2, new IntPtr(1), normalized, 2, 800, out ignored) != IntPtr.Zero;
            }
            if (!current.automationId.SequenceEqual(automationId)) return false;
            if (ModifiersDown()) return false;
            // VK_PACKET sends text, including UTF-16 surrogate pairs, without altering the clipboard.
            // Route control characters to the result window to avoid invoking an application's shortcuts.
            value=Normalize(value);
            // Chromium drops Unicode newline packets. Let the user paste this
            // exact text from the result box without rewriting any rich document.
            if (value.Any(Char.IsControl)) return false;
            var events = new KeyInput[value.Length * 2];
            for (int i=0; i<value.Length; i++) {
                char character=value[i];
                events[i*2] = UnicodeEvent(character, false);
                events[i*2+1] = UnicodeEvent(character, true);
            }
            IntPtr f,h;
            return TryFocus(out f,out h) && f == Foreground && h == Focus &&
                SendInput((uint)events.Length, events, Marshal.SizeOf(typeof(KeyInput))) == (uint)events.Length;
        }
        private static KeyInput UnicodeEvent(char ch, bool up)
        {
            return new KeyInput {type=1, value = new InputUnion {keyboard = new KeyboardData {scan=ch, flags=up ? 6u : 4u}} };
        }
        internal static string Normalize(string text) {return text.Replace("\r\n","\n").Replace('\r','\n');}

        internal bool IsBrowser { get { return browser; } }

        internal string NormalizeCorrectionText(string value)
        {
            string text = Normalize(value);
            if (!browser) return text;
            // Ignore only boundary scaffolding, preserving an internal soft
            // word boundary, joiners, and embedded object markers.
            return text.Replace('\u00a0', ' ').Trim('\u200b', '\ufeff');
        }

        internal sealed class CorrectionSnapshot
        {
            internal readonly string Text;
            internal readonly int SelectionStart, SelectionLength;

            internal CorrectionSnapshot(string text, int selectionStart = -1, int selectionLength = 0)
            {
                Text = text;
                SelectionStart = selectionStart;
                SelectionLength = selectionLength;
            }
        }

        internal CorrectionSnapshot ReadCorrectionSnapshot(int maximum)
        {
            if (!HasSameWindowFocus()) return null;
            if (nativeEdit) return ReadNativeCorrectionSnapshot(maximum);
            try { return ReadAutomationCorrectionSnapshot(maximum); }
            catch (ElementNotAvailableException) { return null; }
            catch (InvalidOperationException) { return null; }
            catch (COMException) { return null; }
        }

        private CorrectionSnapshot ReadAutomationCorrectionSnapshot(int maximum)
        {
            var element = AutomationElement.FocusedElement;
            if (element == null) return null;
            var props = element.Current;
            if (!MatchesAutomationEditor(element)) return null;
            bool editControl = props.ControlType == ControlType.Edit || props.ControlType == ControlType.ComboBox;
            bool recognized = editControl || props.ControlType == ControlType.Document;
            CorrectionSnapshot snapshot = null;
            if (recognized) {
                object valueProvider, textProvider;
                var value = element.TryGetCurrentPattern(ValuePattern.Pattern, out valueProvider) ? (ValuePattern)valueProvider : null;
                if (value != null && value.Current.IsReadOnly) return null;
                if (element.TryGetCurrentPattern(TextPattern.Pattern, out textProvider)) {
                    var pattern = (TextPattern)textProvider;
                    try {
                        var range = pattern.DocumentRange;
                        var isReadOnly = range.GetAttributeValue(TextPattern.IsReadOnlyAttribute);
                        if (Object.Equals(isReadOnly, true) && value == null) return null;
                        if (Object.Equals(isReadOnly, false) || (value != null && !Object.Equals(isReadOnly, true))) {
                            string text = range.GetText(maximum + 1);
                            if (text != null && text.Length > maximum) return null;
                            if (text != null) snapshot = ReadCorrectionRange(pattern, range, text, maximum);
                        }
                    } catch (ElementNotAvailableException) { return null; }
                    catch (InvalidOperationException) { }  // A separate writable ValuePattern can still work.
                    catch (COMException) { }
                }
                if (value != null && (snapshot == null || (browser && IsPresentationOnly(snapshot.Text)))) {
                    // An empty/rich placeholder from TextPattern need not represent
                    // the editor's value. The same writable control can report it directly.
                    try {
                        string text = value.Current.Value;
                        if (text != null && text.Length > maximum) return null;
                        if (text != null) snapshot = new CorrectionSnapshot(NormalizeCorrectionText(text));
                    } catch (InvalidOperationException) { }
                    catch (COMException) { }
                }
            }
            if (snapshot == null && browser && HasSameWindowFocus()) {
                // MSAA can expose the focused text leaf behind a UIA host pane.
                // Read only the focused, unprotected, editable Text value.
                string text;
                if (FocusedWebText(Focus, out text, true) && text != null && text.Length <= maximum)
                    snapshot = new CorrectionSnapshot(NormalizeCorrectionText(text));
            }
            if (snapshot == null || !HasSameWindowFocus() ||
                !MatchesAutomationEditor(AutomationElement.FocusedElement) || !HasSameWindowFocus()) return null;
            return snapshot;
        }

        private bool MatchesAutomationEditor(AutomationElement element)
        {
            if (element == null) return false;
            var props = element.Current;
            return props.HasKeyboardFocus && props.IsEnabled && !props.IsPassword &&
                   automationId.SequenceEqual(element.GetRuntimeId());
        }

        private static bool IsPresentationOnly(string text)
        {
            return text.All(ch => Char.IsWhiteSpace(ch) || ch == '\u200b' || ch == '\ufeff' || ch == '\ufffc');
        }

        private CorrectionSnapshot ReadNativeCorrectionSnapshot(int maximum)
        {
            // Use system-marshalled messages with a size and time limit.
            const uint flags = 0x22, milliseconds = 40;
            IntPtr mask, ignored, copied;
            if ((GetStyle(Focus, -16) & (0x20 | 0x800)) != 0 ||
                GetPasswordChar(Focus, 0xd2, IntPtr.Zero, IntPtr.Zero, flags, milliseconds, out mask) == IntPtr.Zero ||
                mask != IntPtr.Zero) return null;

            int start, end, currentStart, currentEnd;
            var buffer = new StringBuilder(maximum + 2);
            if (SendEditRange(Focus, 0xb0, out start, out end, flags, milliseconds, out ignored) == IntPtr.Zero ||
                ReadEditText(Focus, 0x0d, new IntPtr(buffer.Capacity), buffer, flags, milliseconds, out copied) == IntPtr.Zero ||
                copied.ToInt64() > maximum || !HasSameWindowFocus() ||
                SendEditRange(Focus, 0xb0, out currentStart, out currentEnd, flags, milliseconds, out ignored) == IntPtr.Zero ||
                start != currentStart || end != currentEnd || (GetStyle(Focus, -16) & (0x20 | 0x800)) != 0 ||
                GetPasswordChar(Focus, 0xd2, IntPtr.Zero, IntPtr.Zero, flags, milliseconds, out mask) == IntPtr.Zero ||
                mask != IntPtr.Zero ||
                !HasSameWindowFocus()) return null;

            string text = buffer.ToString();
            if (start < 0 || end < start || end > text.Length) return null;
            return new CorrectionSnapshot(Normalize(text), Normalize(text.Substring(0, start)).Length,
                                        Normalize(text.Substring(start, end - start)).Length);
        }

        private CorrectionSnapshot ReadCorrectionRange(TextPattern pattern, TextPatternRange range, string current, int maximum)
        {
            string text = NormalizeCorrectionText(current);
            try {
                var selection = pattern.GetSelection();
                if (selection != null && selection.Length == 1) {
                    var left = range.Clone();
                    left.MoveEndpointByRange(TextPatternRangeEndpoint.End, selection[0], TextPatternRangeEndpoint.Start);
                    string before = left.GetText(maximum + 1);
                    string selected = selection[0].GetText(maximum + 1);
                    if (before != null && selected != null &&
                        NormalizeReadbackRun(current).StartsWith(NormalizeReadbackRun(before + selected), StringComparison.Ordinal)) {
                        // Normalize selection offsets relative to the full value, not independent ranges.
                        int goneFromStart = browser ? current.Length - current.TrimStart('\u200b', '\ufeff').Length : 0;
                        string prefix = Normalize(before);
                        int start = Math.Max(0, Math.Min(prefix.Length - goneFromStart, text.Length));
                        int end = Math.Max(start, Math.Min(Normalize(before + selected).Length - goneFromStart, text.Length));
                        if (start == end && selected.Length != 0) return new CorrectionSnapshot(text);
                        return new CorrectionSnapshot(text, start, end - start);
                    }
                }
            } catch (InvalidOperationException) { }  // Some providers expose text but no reliable range.
            catch (COMException) { }
            return new CorrectionSnapshot(text);
        }

        private string NormalizeReadbackRun(string text)
        {
            text = Normalize(text);
            return browser ? text.Replace('\u00a0', ' ') : text;
        }

        internal bool HasSameWindowFocus()
        {
            IntPtr foreground, focus;
            return TryFocus(out foreground, out focus) && foreground == Foreground && focus == Focus;
        }

        internal bool CanRetryCorrectionRead()
        {
            if (!browser || !HasSameWindowFocus()) return false;
            try {
                return MatchesAutomationEditor(AutomationElement.FocusedElement) && HasSameWindowFocus();
            } catch (ElementNotAvailableException) { return false; }
            catch (InvalidOperationException) { return false; }
            catch (COMException) { return false; }
        }
        internal bool RestoreAfterPasteClick(IntPtr popup)
        {
            // A click on a nonactivating tool window can momentarily clear the
            // foreground. Only an explicitly clicked Paste may restore the exact
            // target observed when the mouse entered that button; Insert rechecks it.
            var current=GetForegroundWindow();
            return (current==IntPtr.Zero || current==popup) && GetAncestor(Focus,2)==Foreground &&
                SetForegroundWindow(Foreground);
        }
        internal bool InsertDictation(string text,Func<bool> wanted)
        {
            // Right Alt can still be down when a short dictation completes.
            for(int i=0; !nativeEdit && i<12 && ModifiersDown(); i++) {
                if (!wanted()) return false;
                System.Threading.Thread.Sleep(25);
            }
            if (!browser && (nativeEdit || !text.Any(Char.IsControl))) return Insert(text,wanted);
            if (text.Length>32768 || text.Any(c=>Char.IsControl(c) && c!='\r' && c!='\n' && c!='\t')) return false;
            bool sent=false;
            var worker=new System.Threading.Thread(delegate() {
                try { sent=PasteClipboard(text,wanted); } catch (ExternalException) { }
            });
            worker.SetApartmentState(System.Threading.ApartmentState.STA);
            worker.Start();
            worker.Join();
            return sent;
        }
        internal bool InsertReply(string text)
        {
            if (!nativeEdit && (text.Contains("\r") || text.Contains("\n")))
                return PasteClipboard(text);
            return Insert(text);
        }
        internal bool PasteClipboard(string text,Func<bool> wanted=null)
        {
            // Clipboard operations require an STA thread.
            // If the rich editor cannot accept direct Unicode packets (e.g. multiline),
            // supply a normal paste, once the same editable target has been rechecked.
            if (!SameEditor(Capture())) return false;
            if (ModifiersDown()) return false;
            if (wanted!=null && !wanted()) return false;
            try { Clipboard.SetText(text); } catch (ExternalException) { return false; }
            IntPtr f,h;
            if (!TryFocus(out f,out h) || f != Foreground || h != Focus) return false;
            if (wanted!=null && !wanted()) return false;
            if (!SameEditor(Capture()) || ModifiersDown() || (wanted!=null && !wanted())) return false;
            var keys = new[] { ShortcutEvent(0x11,false), ShortcutEvent(0x56,false),
                               ShortcutEvent(0x56,true), ShortcutEvent(0x11,true) };
            return SendInput(4,keys,Marshal.SizeOf(typeof(KeyInput))) == 4;
        }
        private bool SameEditor(FocusedInput current)
        {
            return current!=null && current.Foreground==Foreground && current.Focus==Focus &&
                current.nativeEdit==nativeEdit && (nativeEdit || current.automationId.SequenceEqual(automationId));
        }
        private static bool ModifiersDown() { return new[] { 0x10, 0x11, 0x12, 0x5b, 0x5c }.Any(k => GetAsyncKeyState(k) < 0); }
        private static KeyInput ShortcutEvent(ushort key, bool up)
        {
            return new KeyInput {type=1, value=new InputUnion {keyboard=new KeyboardData {key=key,flags=up?2u:0u}}};
        }
    }
}
