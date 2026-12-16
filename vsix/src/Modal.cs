// Detects an open modal window in SSMS (e.g. connection error, confirmation, save). Runs on a worker thread, not the UI thread.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;

namespace McpSsms
{
    internal static class Modal
    {
        delegate bool EnumProc(IntPtr h, IntPtr l);
        [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc p, IntPtr l);
        [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr h, EnumProc p, IntPtr l);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
        [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
        [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint cmd);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
        const uint GW_OWNER = 4;

        static string Text(IntPtr h) { var sb = new StringBuilder(1024); GetWindowText(h, sb, sb.Capacity); return sb.ToString(); }
        static string Cls(IntPtr h) { var sb = new StringBuilder(256); GetClassName(h, sb, sb.Capacity); return sb.ToString(); }

        // State: modal = the SSMS main window is disabled (true for modal dialogs); list of the process's open windows with their text and buttons.
        public static Dictionary<string, object> State()
        {
            var pid = (uint)Process.GetCurrentProcess().Id;
            var main = Process.GetCurrentProcess().MainWindowHandle;
            var wins = new List<IntPtr>();
            EnumWindows((h, l) =>
            {
                uint p; GetWindowThreadProcessId(h, out p);
                if (p == pid && h != main && IsWindowVisible(h) && GetWindow(h, GW_OWNER) != IntPtr.Zero) wins.Add(h);
                return true;
            }, IntPtr.Zero);
            var modal = main != IntPtr.Zero && !IsWindowEnabled(main);
            var list = new List<object>();
            foreach (var h in wins)
            {
                var title = Text(h); var cls = Cls(h);
                if (cls == "tooltips_class32" || cls.StartsWith("Popup") || (title.Length == 0 && cls != "#32770")) continue;
                var texts = new List<string>(); var buttons = new List<string>();
                EnumChildWindows(h, (c, l) =>
                {
                    var cc = Cls(c); var t = Text(c);
                    if (t.Length == 0) return true;
                    if (cc == "Button") buttons.Add(t.Replace("&", "")); else if (cc == "Static" || cc == "Edit" || cc.StartsWith("RICHEDIT")) texts.Add(t);
                    return true;
                }, IntPtr.Zero);
                var ours = title.StartsWith("MCP SSMS", StringComparison.Ordinal);
                list.Add(new Dictionary<string, object> { { "title", title }, { "class", cls }, { "text", string.Join("\n", texts) }, { "buttons", buttons }, { "enabled", IsWindowEnabled(h) }, { "ours", ours } });
            }
            return new Dictionary<string, object> { { "modal", modal }, { "windows", list } };
        }

        // Short description for error messages; null if there is no modal window (our own confirmation window does not count).
        public static string Describe()
        {
            try
            {
                var s = State();
                if (!(bool)s["modal"]) return null;
                var parts = new List<string>();
                foreach (Dictionary<string, object> w in (List<object>)s["windows"])
                {
                    if ((bool)w["ours"]) continue;
                    var t = (string)w["text"]; if (t.Length > 300) t = t.Substring(0, 300) + "…";
                    parts.Add("'" + w["title"] + "'" + (t.Length > 0 ? ": " + t.Replace("\r", " ").Replace("\n", " ") : ""));
                }
                return parts.Count == 0 ? null : string.Join(" | ", parts);
            }
            catch { return null; }
        }
    }
}
