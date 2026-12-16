// SSMS window name as a prefix of the main window title (to tell windows apart in the taskbar). Not persisted across restarts (except via the MCP_SSMS_LABEL env var).
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Windows;

namespace McpSsms
{
    internal static class WindowTitle
    {
        public static string Label = Environment.GetEnvironmentVariable("MCP_SSMS_LABEL") ?? "";
        static bool _busy, _hooked;
        static string _prefix = "";

        static Window Main { get { return Application.Current != null ? Application.Current.MainWindow : null; } }

        /// <summary>At startup (UI thread): applies the initial label and hooks title changes.</summary>
        public static void Init() { Ui.Run(() => { Hook(); Apply(); }); }

        static void Hook()
        {
            var w = Main; if (w == null || _hooked) return;
            DependencyPropertyDescriptor.FromProperty(Window.TitleProperty, typeof(Window)).AddValueChanged(w, (s, e) => { if (!_busy) Apply(); });
            _hooked = true;
        }

        static void Apply()
        {
            var w = Main; if (w == null) return;
            _busy = true;
            try
            {
                var cur = w.Title ?? ""; var baseTitle = cur;
                if (_prefix.Length > 0 && cur.StartsWith(_prefix, StringComparison.Ordinal)) baseTitle = cur.Substring(_prefix.Length);
                _prefix = string.IsNullOrWhiteSpace(Label) ? "" : Label.Trim() + " - ";
                var nt = _prefix + baseTitle;
                if (nt != cur) w.Title = nt;
            }
            finally { _busy = false; }
        }

        public static object Set(string title)
        {
            Ui.Run(() => { Label = (title ?? "").Trim(); Hook(); Apply(); });
            return Result();
        }

        public static object Prompt()
        {
            var r = Ui.Run(() => Microsoft.VisualBasic.Interaction.InputBox("Name of this SSMS window (shown in the taskbar). Empty = no change.", "MCP SSMS", Label));
            if (!string.IsNullOrWhiteSpace(r)) Set(r);
            return Result();
        }

        static object Result() { return new Dictionary<string, object> { { "title", Ssms.MainTitle() }, { "label", Label } }; }
    }
}
