using System;
using System.Windows.Forms;

namespace Shenggao.Native
{
    // A WinForms Button normally calls Focus on mouse-down, even when the
    // parent returns MA_NOACTIVATE. Keep keyboard access and handle clicks
    // without activating the window, so Paste can see the user's editor.
    internal sealed class ResultAction : Button
    {
        protected override void WndProc(ref Message m)
        {
            if(m.Msg==0x21) { m.Result=new IntPtr(3); return; }
            if(m.Msg==0x201) { Capture=true; return; }
            if(m.Msg==0x202) {
                bool clicked=Capture && ClientRectangle.Contains(PointToClient(Cursor.Position));
                Capture=false;
                if(clicked) PerformClick();
                return;
            }
            base.WndProc(ref m);
        }
    }
}
