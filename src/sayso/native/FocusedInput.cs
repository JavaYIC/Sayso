using System;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Automation;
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
        private static bool FocusedWebText(IntPtr hwnd)
        {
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
                return Convert.ToInt32(node.get_accRole(child))==(int)AccessibleRole.Text &&
                    (state & (int)AccessibleStates.Focused)!=0 &&
                    (state & (int)(AccessibleStates.ReadOnly|AccessibleStates.Protected|AccessibleStates.Unavailable))==0;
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
                if (!editable && !(target.browser && FocusedWebText(focus))) return null;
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
        private static string Normalize(string text) {return text.Replace("\r\n","\n").Replace('\r','\n');}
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
