// Confirmation dialog in SSMS (e.g. "AI wants to write destructive code, allow?"). Closes automatically on timeout = rejection.
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Windows.Interop;

namespace McpSsms
{
    internal static class Confirm
    {
        [DllImport("user32.dll", EntryPoint = "MessageBoxTimeoutW", CharSet = CharSet.Unicode)]
        static extern int MessageBoxTimeout(IntPtr hWnd, string text, string caption, uint type, ushort lang, uint ms);

        const uint MB_YESNO = 4, MB_ICONWARNING = 0x30, MB_DEFBUTTON2 = 0x100, MB_SETFOREGROUND = 0x10000, MB_TOPMOST = 0x40000;
        const int IDYES = 6, MB_TIMEDOUT = 32000;

        public static object Ask(string title, string message, int timeoutSeconds)
        {
            var code = Ui.Run(() =>
            {
                var w = System.Windows.Application.Current != null ? System.Windows.Application.Current.MainWindow : null;
                var h = w != null ? new WindowInteropHelper(w).Handle : IntPtr.Zero;
                var ms = (uint)Math.Max(5, Math.Min(timeoutSeconds, 600)) * 1000;
                try { return MessageBoxTimeout(h, message, title, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST, 0, ms); }
                catch (EntryPointNotFoundException) { return MessageBox.Show(message, title, MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes ? IDYES : 7; }
            });
            var approved = code == IDYES;
            var timedOut = code == MB_TIMEDOUT;
            Log.Write("confirm: " + (approved ? "YES" : timedOut ? "timeout" : "NO") + " (" + title + ")");
            return new Dictionary<string, object> { { "approved", approved }, { "timedOut", timedOut } };
        }
    }
}
