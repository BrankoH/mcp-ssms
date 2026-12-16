// Dodatne operacije: izvedbeni načrt, client statistics, zapiranje in shranjevanje tabov.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

namespace McpSsms
{
    internal static class Extras
    {
        const BindingFlags F = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;

        static bool IsType(object o, string name) { for (var t = o.GetType(); t != null; t = t.BaseType) if (t.Name == name) return true; return false; }
        static void Find(Control c, string typeName, List<Control> r, int d)
        {
            if (c == null || d > 30) return;
            if (IsType(c, typeName)) { r.Add(c); return; }
            foreach (Control ch in c.Controls) Find(ch, typeName, r, d + 1);
        }
        static void FindAll(Control c, string typeName, List<Control> r, int d)
        {
            if (c == null || d > 30) return;
            if (IsType(c, typeName)) r.Add(c);
            foreach (Control ch in c.Controls) FindAll(ch, typeName, r, d + 1);
        }
        static Control Root(Tab t) { return (Ssms.Get(t.Sc, "m_sqlResultsControl") as Control) ?? t.Sc; }
        static void SetProp(object o, string n, object v)
        {
            for (var t = o.GetType(); t != null; t = t.BaseType)
            {
                var p = t.GetProperty(n, F | BindingFlags.DeclaredOnly); if (p != null && p.CanWrite) { p.SetValue(o, v); return; }
                var f = t.GetField(n, F | BindingFlags.DeclaredOnly); if (f != null) { f.SetValue(o, v); return; }
            }
            throw new MissingMemberException(o.GetType().Name + "." + n);
        }
        static bool B(object o, string n) { return Ssms.TryGet(() => (bool)Ssms.Get(o, n), false); }

        // ---- možnosti izvajanja (Include Actual Execution Plan / Client Statistics) ----
        public static Dictionary<string, object> GetOptions(Tab t)
        {
            return new Dictionary<string, object> { { "actualPlan", B(t.Sc, "IsWithShowPlan") }, { "clientStatistics", B(t.Sc, "IsWithClientStatistics") } };
        }
        public static Dictionary<string, object> SetOptions(Tab t, bool? plan, bool? stats)
        {
            if (plan.HasValue) SetProp(t.Sc, "IsWithShowPlan", plan.Value);
            if (stats.HasValue) SetProp(t.Sc, "IsWithClientStatistics", stats.Value);
            return GetOptions(t);
        }

        // ---- izvedbeni načrt ----
        public static List<object> PlanXmls(Tab t)
        {
            var list = new List<Control>(); FindAll(Root(t), "ShowPlanControl", list, 0);
            var res = new List<object>();
            foreach (var c in list)
            {
                string xml = null;
                foreach (var m in new[] { "GetShowPlanXml", "GetExecutionPlanXml" })
                {
                    try { if (Ssms.Has(c, m)) { xml = Ssms.S(Ssms.Call(c, m)); if (!string.IsNullOrWhiteSpace(xml)) break; } } catch { }
                }
                if (!string.IsNullOrWhiteSpace(xml)) res.Add(xml);
            }
            return res;
        }

        public static void StartEstimatedPlan(Tab t, string expectedCode)
        {
            if (!Ssms.Connected(t)) throw new InvalidOperationException("Tab ni povezan s strežnikom.");
            if (expectedCode != null && Ssms.GetCode(t) != expectedCode) throw new InvalidOperationException("Koda v tabu se je spremenila od preverjanja.");
            Ssms.Call(t.Sc, "OnShowEstimatedPlan", t.Sc, EventArgs.Empty);
        }

        // ---- client statistics ----
        public static Dictionary<string, object> ClientStats(Tab t)
        {
            var pages = new List<Control>(); FindAll(Root(t), "ClientStatistics", pages, 0);
            var grids = new List<object>();
            foreach (var p in pages)
            {
                var gs = new List<Control>(); CollectGrids(p, gs, 0);
                foreach (var g in gs) grids.Add(ReadGrid(g));
            }
            return new Dictionary<string, object> { { "pages", pages.Count }, { "grids", grids } };
        }
        static void CollectGrids(Control c, List<Control> r, int d)
        {
            if (c == null || d > 30) return;
            if (IsType(c, "GridControl")) { r.Add(c); return; }
            foreach (Control ch in c.Controls) CollectGrids(ch, r, d + 1);
        }
        static Dictionary<string, object> ReadGrid(Control g)
        {
            var st = Ssms.Get(g, "GridStorage"); var d = new Dictionary<string, object>();
            if (st == null) { d["error"] = "brez GridStorage"; return d; }
            long rows = Ssms.TryGet(() => Convert.ToInt64(Ssms.Call(st, "NumRows")), 0L);
            int cols = Ssms.TryGet(() => Convert.ToInt32(Ssms.Get(g, "ColumnsNumber")), 0);
            if (cols <= 0) cols = Ssms.TryGet(() => Convert.ToInt32(Ssms.Get(st, "TotalNumberOfColumns")), 0);
            var headers = Ssms.TryGet(() => (Ssms.S(Ssms.Call(g, "GetHeadersText")) ?? "").Split('\t').ToList(), new List<string>());
            if (rows > 0 && Ssms.Has(st, "EnsureRowsInBuf")) { try { Ssms.Call(st, "EnsureRowsInBuf", 0L, Math.Min(rows, 500L)); } catch { } }
            var data = new List<object>();
            for (long r = 0; r < Math.Min(rows, 500L); r++)
            {
                var row = new object[cols];
                for (int c = 0; c < cols; c++) { try { row[c] = Ssms.S(Ssms.Call(st, "GetCellDataAsString", r, c)); } catch (Exception e) { row[c] = "<napaka: " + e.GetBaseException().Message + ">"; } }
                data.Add(row);
            }
            d["headers"] = headers; d["rows"] = data; d["rowCount"] = rows;
            return d;
        }
        public static bool InClientStats(Control c) { for (var p = c; p != null; p = p.Parent) if (IsType(p, "ClientStatistics")) return true; return false; }

        // ---- zapiranje in shranjevanje ----
        public static bool IsDirty(Tab t) { return Ssms.TryGet(() => !(bool)((dynamic)t.Window).Document.Saved, false); }
        public static string DocPath(Tab t) { return Ssms.TryGet(() => (string)((dynamic)t.Window).Document.FullName, null); }

        public static volatile string CloseError;

        public static void CloseStart(Tab t, bool discard)
        {
            if (Ssms.Executing(t)) throw new InvalidOperationException("Tab se izvaja; najprej cancel_execute.");
            if (IsDirty(t) && !discard) throw new InvalidOperationException("Tab ima neshranjene spremembe. Shrani ga (save_tab) ali podaj discard_changes=true.");
            var w = t.Window; CloseError = null;
            Ui.Post(() =>
            {
                try
                {
                    var m = w.GetType().GetMethods().First(x => x.Name == "Close" && x.GetParameters().Length == 1);
                    var pt = m.GetParameters()[0].ParameterType;
                    m.Invoke(w, new object[] { pt.IsEnum ? Enum.ToObject(pt, 2) : Convert.ChangeType(2, pt) }); // vsSaveChangesNo
                }
                catch (Exception e) { CloseError = e.GetBaseException().Message; Log.Write("close_tab: " + CloseError); }
            });
        }

        public static string Save(Tab t, string path)
        {
            var doc = ((dynamic)t.Window).Document;
            if (!string.IsNullOrEmpty(path)) { doc.Save(path); return (string)doc.FullName; }
            var cur = DocPath(t);
            if (string.IsNullOrEmpty(cur) || !System.IO.Path.IsPathRooted(cur) || cur.StartsWith(System.IO.Path.GetTempPath(), StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Tab še nima datoteke; podaj 'path'.");
            doc.Save(); return (string)doc.FullName;
        }
    }
}
