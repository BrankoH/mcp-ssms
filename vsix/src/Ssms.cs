// Helpers for SSMS 22: UI thread, tabs (frame -> SqlScriptEditorControl + ITextBuffer), connection, grid. Mostly reflection (no hard references to internal types).
using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.Data;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using System.Windows.Interop;
using System.Windows.Threading;
using Microsoft.VisualStudio.Text;
using Microsoft.VisualStudio.Text.Editor;

namespace McpSsms
{
    internal sealed class Tab
    {
        public string Id, Moniker, Caption;
        public object Frame, Window;
        public Control Sc;
        public ITextBuffer Buf;
    }

    internal static class Ui
    {
        public static Dispatcher Captured;
        static Dispatcher D { get { var a = System.Windows.Application.Current; return (a != null ? a.Dispatcher : null) ?? Captured; } }
        public static T Run<T>(Func<T> f)
        {
            var d = D; if (d == null) throw new InvalidOperationException("The SSMS UI thread is not available yet.");
            if (d.CheckAccess()) return f();
            return (T)d.Invoke(f, DispatcherPriority.Normal);
        }
        public static void Run(Action a) { Run<object>(() => { a(); return null; }); }
        public static void Post(Action a) { var d = D; if (d == null) throw new InvalidOperationException("The SSMS UI thread is not available yet."); d.BeginInvoke(a, DispatcherPriority.Normal); }
    }

    /// <summary>Weak registry of text views (SQL code view + Messages view), used to find the selection and messages of a given tab.</summary>
    internal static class Views
    {
        static readonly List<WeakReference<IWpfTextView>> All = new List<WeakReference<IWpfTextView>>();
        static readonly ConditionalWeakTable<IWpfTextView, object> Owner = new ConditionalWeakTable<IWpfTextView, object>();
        [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr h);

        public static void Register(IWpfTextView v)
        {
            lock (All)
            {
                All.RemoveAll(w => { IWpfTextView t; return !w.TryGetTarget(out t) || t.IsClosed; });
                All.Add(new WeakReference<IWpfTextView>(v));
            }
        }

        public static List<IWpfTextView> For(Control sc)
        {
            List<IWpfTextView> vs;
            lock (All) { vs = All.Select(w => { IWpfTextView t; return w.TryGetTarget(out t) ? t : null; }).Where(t => t != null && !t.IsClosed).ToList(); }
            var res = new List<IWpfTextView>();
            foreach (var v in vs)
            {
                object o;
                if (!Owner.TryGetValue(v, out o)) { o = FindScriptControl(v); if (o != null) Owner.Add(v, o); }
                if (ReferenceEquals(o, sc)) res.Add(v);
            }
            return res;
        }

        static Control FindScriptControl(IWpfTextView v)
        {
            try
            {
                var src = System.Windows.PresentationSource.FromVisual(v.VisualElement) as HwndSource; if (src == null) return null;
                for (var h = src.Handle; h != IntPtr.Zero; h = GetParent(h))
                    for (var c = Control.FromHandle(h) ?? Control.FromChildHandle(h); c != null; c = c.Parent)
                        for (var t = c.GetType(); t != null; t = t.BaseType) if (t.Name == "SqlScriptEditorControl") return c;
            }
            catch { }
            return null;
        }
    }

    internal static class Ssms
    {
        const BindingFlags F = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;

        // ---- reflection ----
        public static object Get(object o, string n)
        {
            if (o == null) return null;
            for (var t = o.GetType(); t != null; t = t.BaseType)
            {
                var p = t.GetProperty(n, F | BindingFlags.DeclaredOnly); if (p != null && p.GetIndexParameters().Length == 0) return p.GetValue(o);
                var f = t.GetField(n, F | BindingFlags.DeclaredOnly); if (f != null) return f.GetValue(o);
            }
            return null;
        }
        public static object Call(object o, string n, params object[] a)
        {
            for (var t = o.GetType(); t != null; t = t.BaseType)
            {
                foreach (var m in t.GetMethods(F | BindingFlags.DeclaredOnly).Where(m => m.Name == n && m.GetParameters().Length == a.Length))
                {
                    var ps = m.GetParameters(); bool ok = true;
                    for (int i = 0; i < ps.Length; i++) if (a[i] != null && !ps[i].ParameterType.IsAssignableFrom(a[i].GetType())) { ok = false; break; }
                    if (ok) return m.Invoke(o, a);
                }
            }
            throw new MissingMethodException(o.GetType().Name + "." + n);
        }
        public static bool Has(object o, string n) { for (var t = o.GetType(); t != null; t = t.BaseType) if (t.GetMethods(F | BindingFlags.DeclaredOnly).Any(m => m.Name == n)) return true; return false; }
        public static string S(object o) { try { return o == null ? null : Convert.ToString(o); } catch { return null; } }
        public static T TryGet<T>(Func<T> f, T def) { try { return f(); } catch { return def; } }
        public static Type Find(string n)
        {
            foreach (var a in AppDomain.CurrentDomain.GetAssemblies()) { try { var t = a.GetType(n); if (t != null) return t; } catch { } }
            return FindLoose(n);
        }

        // Fallback for SSMS versions that moved a type to another namespace or load its assembly lazily:
        // load not-yet-loaded SSMS assemblies of the relevant families, then match by simple type name.
        static readonly System.Collections.Generic.Dictionary<string, Type> LooseCache = new System.Collections.Generic.Dictionary<string, Type>();
        static bool _loadedFamilies;
        // For error messages: types whose name contains `part` (namespace, assembly), to see where an API moved.
        public static string Diag(string part)
        {
            var r = new List<string>();
            foreach (var a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types; try { types = a.GetTypes(); } catch (ReflectionTypeLoadException e) { types = e.Types.Where(x => x != null).ToArray(); } catch { continue; }
                foreach (var t in types) { if (t.Name.IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0 && r.Count < 8) r.Add(t.FullName + " [" + a.GetName().Name + "]"); }
            }
            return r.Count == 0 ? "none" : string.Join("; ", r);
        }

        public static Type FindLoose(string fullName)
        {
            lock (LooseCache)
            {
                Type c; if (LooseCache.TryGetValue(fullName, out c)) return c;
                if (!_loadedFamilies)
                {
                    _loadedFamilies = true;
                    // SSMS loads some assemblies only when first needed (e.g. SQLEditors.dll with ScriptFactory
                    // is loaded with the first query window), so load the relevant families now.
                    string[] families = { "RegSvr", "RegisteredServers", "VSIntegration", "SqlTools", "SQLEditors", "SqlWorkbench", "ConnectionDlg", "ObjectExplorer" };
                    try
                    {
                        var dir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
                        var loaded = new System.Collections.Generic.HashSet<string>(AppDomain.CurrentDomain.GetAssemblies().Select(x => x.GetName().Name), StringComparer.OrdinalIgnoreCase);
                        foreach (var f in Directory.GetFiles(dir, "*.dll", SearchOption.AllDirectories))
                        {
                            var nm = Path.GetFileNameWithoutExtension(f);
                            if (loaded.Contains(nm)) continue;
                            if (!families.Any(p => nm.IndexOf(p, StringComparison.OrdinalIgnoreCase) >= 0)) continue;
                            try { System.Reflection.Assembly.LoadFrom(f); loaded.Add(nm); } catch { }
                        }
                    }
                    catch { }
                }
                // Exact name first (the assembly may just have been loaded).
                foreach (var a in AppDomain.CurrentDomain.GetAssemblies()) { try { var t = a.GetType(fullName); if (t != null) { LooseCache[fullName] = t; return t; } } catch { } }
                // Then by simple name (moved namespace); prefer Microsoft types, public ones first.
                var simple = fullName.Substring(fullName.LastIndexOf('.') + 1);
                Type found = null; int best = -1;
                foreach (var a in AppDomain.CurrentDomain.GetAssemblies())
                {
                    Type[] types; try { types = a.GetTypes(); } catch (System.Reflection.ReflectionTypeLoadException e) { types = e.Types.Where(x => x != null).ToArray(); } catch { continue; }
                    foreach (var t in types)
                    {
                        if (t.Name != simple) continue;
                        int score = (t.IsPublic ? 1 : 0) + ((t.Namespace ?? "").StartsWith("Microsoft.", StringComparison.Ordinal) ? 2 : 0);
                        if (score > best) { best = score; found = t; }
                    }
                }
                if (found != null) LooseCache[fullName] = found; // do not cache misses: the assembly may load later
                return found;
            }
        }

        // ---- basics ----
        public static string SsmsVersion()
        {
            try { var fi = FileVersionInfo.GetVersionInfo(Process.GetCurrentProcess().MainModule.FileName); return fi.ProductVersion ?? fi.FileVersion; } catch { return ""; }
        }
        public static string MainTitle()
        {
            return Ui.Run(() => { var w = System.Windows.Application.Current != null ? System.Windows.Application.Current.MainWindow : null; return w != null ? w.Title : Process.GetCurrentProcess().MainWindowTitle; });
        }
        public static object Service(Type t) { return Global(t); }
        static object Global(Type t) { return Find("Microsoft.VisualStudio.Shell.Package").GetMethod("GetGlobalService", new[] { typeof(Type) }).Invoke(null, new object[] { t }); }
        static dynamic Dte() { return Global(Find("EnvDTE.DTE")); }

        static object _adapters;
        static object Adapters()
        {
            if (_adapters != null) return _adapters;
            var cm = Global(Find("Microsoft.VisualStudio.ComponentModelHost.SComponentModel"));
            var adT = Find("Microsoft.VisualStudio.Editor.IVsEditorAdaptersFactoryService");
            _adapters = Find("Microsoft.VisualStudio.ComponentModelHost.IComponentModel").GetMethod("GetService").MakeGenericMethod(adT).Invoke(cm, null);
            return _adapters;
        }

        // ---- tabs (call on the UI thread) ----
        public static List<Tab> Tabs()
        {
            var res = new List<Tab>();
            dynamic dte = Dte();
            var vsu = Find("Microsoft.VisualStudio.Shell.VsShellUtilities");
            var gp = Find("Microsoft.VisualStudio.Shell.ServiceProvider").GetProperty("GlobalProvider").GetValue(null);
            var isOpen = vsu.GetMethods().First(x => x.Name == "IsDocumentOpen" && x.GetParameters().Length == 6 && x.GetParameters()[1].ParameterType == typeof(string));
            var ft = Find("Microsoft.VisualStudio.Shell.Interop.IVsWindowFrame"); var getP = ft.GetMethod("GetProperty");
            var pid = Find("Microsoft.VisualStudio.Shell.Interop.__VSFPROPID");
            int idView = (int)Enum.Parse(pid, "VSFPROPID_DocView"), idData = (int)Enum.Parse(pid, "VSFPROPID_DocData");
            foreach (dynamic w in dte.Windows)
            {
                try
                {
                    if (S(w.Kind) != "Document") continue;
                    string doc = S(w.Document.FullName); if (doc == null) continue;
                    var args = new object[] { gp, doc, Guid.Empty, null, 0u, null }; isOpen.Invoke(null, args);
                    var frame = args[5]; if (frame == null) continue;
                    var a1 = new object[] { idView, null }; getP.Invoke(frame, a1);
                    var sc = a1[1] as Control; if (sc == null || !IsScript(sc)) continue;
                    var a2 = new object[] { idData, null }; getP.Invoke(frame, a2);
                    ITextBuffer buf = null;
                    if (a2[1] != null) buf = Adapters().GetType().GetMethod("GetDocumentBuffer").Invoke(Adapters(), new[] { a2[1] }) as ITextBuffer;
                    var tab = new Tab { Id = System.IO.Path.GetFileNameWithoutExtension(doc).TrimEnd('.'), Moniker = doc, Caption = S(w.Caption), Frame = frame, Window = w, Sc = sc, Buf = buf };
                    string want; if (Names.TryGetValue(tab.Id, out want) && TabName(tab) != want) { try { SetOwnerCaption(tab, want); tab.Caption = S(w.Caption); } catch { } }
                    res.Add(tab);
                }
                catch (Exception e) { Log.Write("Tabs: skipped frame: " + e.GetBaseException().Message); }
            }
            return res;
        }
        static bool IsScript(Control c) { for (var t = c.GetType(); t != null; t = t.BaseType) if (t.Name == "SqlScriptEditorControl") return true; return false; }

        public static string ActiveMoniker() { try { return S(((dynamic)Dte()).ActiveDocument.FullName); } catch { return null; } }

        public static string TabName(Tab t)
        {
            var c = t.Caption ?? t.Id; int i = c.IndexOf(" - ", StringComparison.Ordinal); return (i > 0 ? c.Substring(0, i) : c).Trim().TrimEnd('*').Trim();
        }

        public static Tab Resolve(List<Tab> tabs, string spec)
        {
            if (tabs.Count == 0) throw new InvalidOperationException("No query tab is open in SSMS.");
            if (string.IsNullOrEmpty(spec))
            {
                var am = ActiveMoniker(); var a = tabs.FirstOrDefault(t => t.Moniker == am);
                if (a == null) throw new InvalidOperationException("No active query tab; provide 'tab'.");
                return a;
            }
            var hit = tabs.FirstOrDefault(t => string.Equals(t.Id, spec, StringComparison.OrdinalIgnoreCase))
                   ?? tabs.FirstOrDefault(t => string.Equals(TabName(t), spec, StringComparison.OrdinalIgnoreCase))
                   ?? tabs.FirstOrDefault(t => (t.Caption ?? "").StartsWith(spec, StringComparison.OrdinalIgnoreCase));
            if (hit == null) throw new InvalidOperationException("Tab '" + spec + "' does not exist. Open tabs: " + string.Join(", ", tabs.Select(t => TabName(t) + " [" + t.Id + "]")));
            return hit;
        }

        // ---- connection ----
        static object Conn(Tab t) { return Get(t.Sc, "m_connection"); }
        public static string Database(Tab t) { return S(Get(Conn(t), "Database")); }
        public static bool Executing(Tab t) { return TryGet(() => (bool)Get(t.Sc, "IsExecuting"), false); }
        public static bool Connected(Tab t) { return TryGet(() => (bool)Get(t.Sc, "IsConnected"), false); }
        static readonly Regex Spid = new Regex(@"\(([^()]*)\s\((\d+)\)\)\s*$", RegexOptions.Compiled);

        public static Dictionary<string, object> TabInfo(Tab t, bool active, bool full)
        {
            var ci = Get(t.Sc, "Connection");
            var d = new Dictionary<string, object>
            {
                { "id", t.Id }, { "name", TabName(t) }, { "caption", t.Caption },
                { "server", S(Get(ci, "ServerName")) ?? S(Get(Conn(t), "DataSource")) }, { "database", Database(t) },
                { "login", S(Get(ci, "UserName")) }, { "connected", Connected(t) }, { "executing", Executing(t) },
                { "dirty", TryGet(() => !(bool)((dynamic)t.Window).Document.Saved, false) }, { "active", active },
                { "length", t.Buf != null ? t.Buf.CurrentSnapshot.Length : -1 },
            };
            var m = Spid.Match(t.Caption ?? ""); d["spid"] = m.Success ? (object)int.Parse(m.Groups[2].Value) : null;
            if (full) { d["authType"] = S(Get(ci, "AuthenticationType")); d["serverVersion"] = S(Get(Conn(t), "ServerVersion")); }
            return d;
        }

        // ---- code ----
        public static string GetCode(Tab t) { return t.Buf != null ? t.Buf.CurrentSnapshot.GetText() : S(Call(t.Sc, "GetEditorText")); }
        public static int SetCode(Tab t, string code, bool append)
        {
            if (t.Buf == null) throw new InvalidOperationException("The tab editor is not accessible.");
            using (var e = t.Buf.CreateEdit())
            {
                var len = t.Buf.CurrentSnapshot.Length;
                if (append) e.Insert(len, code); else e.Replace(0, len, code);
                e.Apply(); if (e.Canceled) throw new InvalidOperationException("SSMS rejected the code change (the tab may be read-only).");
            }
            return t.Buf.CurrentSnapshot.Length;
        }

        // ---- execution ----
        public static void StartExecute(Tab t, string expected)
        {
            if (!Connected(t)) throw new InvalidOperationException("Tab is not connected to a server.");
            if (Executing(t)) throw new InvalidOperationException("Tab is already executing a query.");
            if (expected != null && GetCode(t) != expected) throw new InvalidOperationException("The code in the tab has changed since it was reviewed; execution cancelled.");
            foreach (var v in Views.For(t.Sc)) { try { if (v.TextBuffer.ContentType.TypeName == "SQL" && !v.Selection.IsEmpty) v.Selection.Clear(); } catch { } }
            Call(t.Sc, "OnExecScript", t.Sc, EventArgs.Empty);
        }
        public static void Cancel(Tab t)
        {
            if (Has(t.Sc, "DoCancelExec")) Call(t.Sc, "DoCancelExec"); else if (Has(t.Sc, "SyncCancelExecution")) Call(t.Sc, "SyncCancelExecution"); else throw new MissingMethodException("cancel execution");
        }
        public static void SetDatabase(Tab t, string db) { Call(t.Sc, "ChangeDatabaseConnection", db); }

        static readonly Dictionary<string, string> Names = new Dictionary<string, string>();
        public static void Rename(Tab t, string name)
        {
            if (string.IsNullOrEmpty(name)) Names.Remove(t.Id); else Names[t.Id] = name;
            SetOwnerCaption(t, name);
        }
        static void SetOwnerCaption(Tab t, string name)
        {
            var ft = Find("Microsoft.VisualStudio.Shell.Interop.IVsWindowFrame"); var pid = Find("Microsoft.VisualStudio.Shell.Interop.__VSFPROPID");
            ft.GetMethod("SetProperty").Invoke(t.Frame, new object[] { (int)Enum.Parse(pid, "VSFPROPID_OwnerCaption"), string.IsNullOrEmpty(name) ? "%2" : name });
        }

        public static void NewQueryCommand() { ((dynamic)Dte()).ExecuteCommand("File.NewQuery"); }
        // Opens the file in SSMS itself (the tab is bound to the file: Ctrl+S saves it).
        public static void OpenFileCommand(string path) { ((dynamic)Dte()).ItemOperations.OpenFile(path); }
        public static void Activate(Tab t) { ((dynamic)t.Window).Activate(); }

        // ---- results ----
        static void Walk(Control c, List<Control> g, int d)
        {
            if (c == null || d > 30) return;
            for (var t = c.GetType(); t != null; t = t.BaseType) if (t.Name == "GridControl") { g.Add(c); return; }
            foreach (Control ch in c.Controls) Walk(ch, g, d + 1);
        }
        static int[] Rel(Control c, Control root) { int x = 0, y = 0; for (var k = c; k != null && k != root; k = k.Parent) { x += k.Left; y += k.Top; } return new[] { y, x }; }

        public static Dictionary<string, object> Results(Tab t, int maxRows)
        {
            var root = (Get(t.Sc, "m_sqlResultsControl") as Control) ?? t.Sc; var grids = new List<Control>(); Walk(root, grids, 0);
            grids = grids.Where(g => !Extras.InClientStats(g)).OrderBy(g => Rel(g, root)[0]).ThenBy(g => Rel(g, root)[1]).ToList();
            var sets = new List<object>();
            foreach (var g in grids)
            {
                var st = Get(g, "GridStorage"); if (st == null) continue;
                long rows = Convert.ToInt64(Call(st, "NumRows")); int total = Convert.ToInt32(Get(st, "TotalNumberOfColumns"));
                var names = Get(st, "ColumnNames") as StringCollection; long n = Math.Min(rows, maxRows);
                var cols = new List<object>();
                for (int c = 1; c < total; c++) cols.Add(new Dictionary<string, object> { { "name", names != null && c - 1 < names.Count ? names[c - 1] : "col" + c }, { "type", ColType(st, c - 1) } });
                if (n > 0 && Has(st, "EnsureRowsInBuf")) { try { Call(st, "EnsureRowsInBuf", 0L, n); } catch { } }
                var data = new List<object>();
                for (long r = 0; r < n; r++)
                {
                    var row = new object[total - 1];
                    for (int c = 1; c < total; c++) { try { row[c - 1] = (bool)Call(st, "IsCellDataNull", r, c) ? null : (string)Call(st, "GetCellDataAsString", r, c); } catch (Exception e) { row[c - 1] = "<error: " + e.GetBaseException().Message + ">"; } }
                    data.Add(row);
                }
                sets.Add(new Dictionary<string, object> { { "columns", cols }, { "rows", data }, { "rowCount", rows }, { "truncated", rows > n } });
            }
            string msg = null;
            foreach (var v in Views.For(t.Sc)) { if (!ReferenceEquals(v.TextBuffer, t.Buf) && v.TextBuffer.ContentType.TypeName != "SQL") { msg = v.TextBuffer.CurrentSnapshot.GetText(); break; } }
            string mdiag = null;
            _exclude = t.Buf; if (msg == null) msg = MessagesFromControls(root, out mdiag);
            var res = new Dictionary<string, object> { { "resultSets", sets }, { "messages", msg }, { "gridCount", grids.Count } };
            if (grids.Count == 0 && msg == null) res["diag"] = Diag(t, root);
            if (mdiag != null && msg == null) res["messagesDiag"] = mdiag;
            return res;
        }

        static void FindText(Control c, List<Control> r, int d)
        {
            if (c == null || d > 30) return;
            for (var t = c.GetType(); t != null; t = t.BaseType) if (t.Name.IndexOf("TextResultsView", StringComparison.Ordinal) >= 0 || t.Name == "VSTextEditorTabPage") { r.Add(c); break; }
            foreach (Control ch in c.Controls) FindText(ch, r, d + 1);
        }
        static ITextBuffer _exclude;
        static ITextBuffer BufferIn(object o, int depth, HashSet<object> seen, System.Text.StringBuilder log)
        {
            if (o == null || depth > 3 || !seen.Add(o)) return null;
            var b = o as ITextBuffer; if (b != null) return ReferenceEquals(b, _exclude) ? null : b;
            var tv = o as ITextView; if (tv != null) return ReferenceEquals(tv.TextBuffer, _exclude) ? null : tv.TextBuffer;
            var host = o as IWpfTextViewHost; if (host != null) return ReferenceEquals(host.TextView.TextBuffer, _exclude) ? null : host.TextView.TextBuffer;
            for (var t = o.GetType(); t != null && t != typeof(object) && t != typeof(Control) && t != typeof(System.ComponentModel.Component); t = t.BaseType)
                foreach (var f in t.GetFields(F | BindingFlags.DeclaredOnly))
                {
                    if (f.FieldType.IsPrimitive || f.FieldType == typeof(string) || f.FieldType.IsEnum) continue;
                    object v; try { v = f.GetValue(o); } catch { continue; }
                    if (v == null) continue;
                    if (depth == 0) log.Append(' ').Append(f.Name).Append(':').Append(v.GetType().Name);
                    var r = BufferIn(v, depth + 1, seen, log); if (r != null) return r;
                }
            return null;
        }
        static string MessagesFromControls(Control root, out string diag)
        {
            diag = null; var pages = new List<Control>(); FindText(root, pages, 0); var log = new System.Text.StringBuilder();
            foreach (var p in pages)
            {
                var seen = new HashSet<object>(); log.Append("[").Append(p.GetType().Name).Append(":");
                var b = BufferIn(p, 0, seen, log); log.Append("] ");
                if (b != null) return b.CurrentSnapshot.GetText();
                foreach (Control ch in p.Controls) { b = BufferIn(ch, 0, seen, log); if (b != null) return b.CurrentSnapshot.GetText(); }
            }
            diag = "text pages=" + pages.Count + " " + log; return null;
        }

        static void Tree(Control c, System.Text.StringBuilder sb, int d)
        {
            if (c == null || d > 7) return;
            sb.Append(new string(' ', d * 2)).Append(c.GetType().Name).Append(' ').Append(c.Width).Append('x').Append(c.Height).Append(c.Visible ? "" : " (hidden)").Append('\n');
            foreach (Control ch in c.Controls) Tree(ch, sb, d + 1);
        }
        static string Diag(Tab t, Control root)
        {
            var sb = new System.Text.StringBuilder();
            sb.Append("m_sqlResultsControl=").Append(root == null ? "null" : root.GetType().FullName).Append('\n');
            try { sb.Append("IsExecuting=").Append(Executing(t)).Append(" views=").Append(Views.For(t.Sc).Count).Append('\n'); foreach (var v in Views.For(t.Sc)) sb.Append(" view ").Append(v.TextBuffer.ContentType.TypeName).Append(" len=").Append(v.TextBuffer.CurrentSnapshot.Length).Append('\n'); } catch (Exception e) { sb.Append(e.Message).Append('\n'); }
            Tree(root, sb, 0);
            sb.Append("--- sc:\n"); Tree(t.Sc, sb, 0);
            return sb.ToString();
        }

        static string ColType(object st, int idx)
        {
            try { var row = Call(st, "GetSchemaRow", idx) as DataRow; if (row != null && row.Table.Columns.Contains("DataTypeName")) return S(row["DataTypeName"]) ?? ""; } catch { }
            return "";
        }
    }
}
