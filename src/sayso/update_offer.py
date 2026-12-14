"""One-time, non-modal update offer for versions predating the in-app update button."""
import ctypes as ct
from ctypes import wintypes as w

from app_update import install_target, launch, target_windows, windows_version


def show_offer(package, release, port):
    import clr
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Windows.Forms")
    from System import IntPtr
    from System.Drawing import Color, Font, FontStyle, Icon, Point, Size
    from System.Windows.Forms import (
        Application,
        ApplicationContext,
        Button,
        FlatStyle,
        Form,
        FormBorderStyle,
        FormStartPosition,
        Label,
        Screen,
        Timer,
    )
    user = ct.WinDLL("user32")
    try:
        user.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
    except AttributeError:
        pass
    user.GetWindowRect.argtypes = [w.HWND, ct.POINTER(w.RECT)]
    user.IsIconic.argtypes = [w.HWND]
    user.IsWindowVisible.argtypes = [w.HWND]
    Application.EnableVisualStyles()
    context = ApplicationContext()
    form = Form()
    from pathlib import Path
    form.Icon = Icon(str(Path(__file__).resolve().parent / "web" / "icons" / "brand.ico"))
    form.Text = "Sayso 更新"
    form.ShowInTaskbar = False
    form.FormBorderStyle = getattr(FormBorderStyle, "None")
    form.StartPosition = FormStartPosition.Manual
    form.BackColor = Color.FromArgb(249, 249, 249)
    form.ClientSize = Size(318, 109)
    form.Font = Font("Microsoft YaHei UI", 9)
    # The offer follows the app without taking the keyboard away from it.
    get_style = user.GetWindowLongPtrW
    get_style.argtypes = [w.HWND, ct.c_int]
    get_style.restype = ct.c_ssize_t
    set_style = user.SetWindowLongPtrW
    set_style.argtypes = [w.HWND, ct.c_int, ct.c_ssize_t]
    set_style.restype = ct.c_ssize_t
    handle = form.Handle.ToInt64()
    set_style(handle, -20, get_style(handle, -20) | 0x08000000 | 0x80)
    title = Label()
    title.Text, title.AutoSize, title.Location = f"Sayso {release['version']} 可升级", True, Point(14,11)
    title.Font = Font("Microsoft YaHei UI", 10, FontStyle.Bold)
    info = Label()
    info.Text, info.AutoSize, info.Location = "升级会重启，请先复制需要保留的成稿。", True, Point(14,39)
    info.ForeColor = Color.FromArgb(99,99,99)
    yes, later = Button(), Button()
    yes.Text, yes.Location, yes.Size = "升级并重启", Point(185,67), Size(118,31)
    later.Text, later.Location, later.Size = "稍后", Point(103,67), Size(70,31)
    for button, bg, fg in [(yes, 33, 255), (later, 233, 33)]:
        button.FlatStyle = FlatStyle.Flat
        button.FlatAppearance.BorderSize = 0
        button.BackColor = Color.FromArgb(bg,bg,bg)
        button.ForeColor = Color.FromArgb(fg,fg,fg)
    for control in (title, info, later, yes):
        form.Controls.Add(control)
    target = install_target(package.parent, release["name"])
    hidden_for = None
    current = None

    def install(sender, event):
        yes.Enabled = False
        try:
            launch(package, ["--apply-update", "--port", str(port)])
        except OSError:
            yes.Enabled = True
            info.Text = "更新助手未能启动，请重试。"
            return
        context.ExitThread()

    def defer(sender, event):
        nonlocal hidden_for
        hidden_for = current
        form.Hide()
        set_style(form.Handle.ToInt64(), -8, 0)

    def tick(sender, event):
        nonlocal hidden_for, current
        try:
            if windows_version(target) != release["from"]:
                context.ExitThread()
                return
        except (OSError, ValueError):
            return
        hwnd = next(iter(target_windows(target)), None)
        if hwnd != current:
            hidden_for = None
            current = hwnd
        if not hwnd or hwnd == hidden_for or user.IsIconic(hwnd) or not user.IsWindowVisible(hwnd):
            if form.Visible:
                form.Hide()
                set_style(form.Handle.ToInt64(), -8, 0)
            return
        rect = w.RECT()
        if not user.GetWindowRect(hwnd, ct.byref(rect)):
            return
        area = Screen.FromHandle(IntPtr(hwnd)).WorkingArea
        scale = form.DeviceDpi / 96 if hasattr(form, "DeviceDpi") else 1
        x = max(area.Left, min(rect.right - form.Width - round(15*scale), area.Right-form.Width))
        y = max(area.Top, min(rect.top + round(40*scale), area.Bottom-form.Height))
        if form.Left != x or form.Top != y:
            form.Location = Point(x,y)
        if not form.Visible:
            # Make this an owned tool window. Windows keeps it with its app in
            # the Z order even when Codex or a different app owns the foreground.
            set_style(form.Handle.ToInt64(), -8, hwnd)
            form.Show()
            set_style(form.Handle.ToInt64(), -8, hwnd)

    later.Click += defer
    yes.Click += install
    timer = Timer()
    timer.Interval = 550
    timer.Tick += tick
    timer.Start()
    try:
        Application.Run(context)
    finally:
        timer.Dispose()
        form.Dispose()
        context.Dispose()
