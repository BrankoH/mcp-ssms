// Implementation of protocol methods (broker -> VSIX). Called from a worker thread; SSMS is accessed via Ui.Run. Protocol: broker/docs/protocol.md
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading;

namespace McpSsms
{
    internal static class Ops
    {
        static string Str(Dictionary<string, object> p, string k) { object v; return p.TryGetValue(k, out v) && v != null ? Convert.ToString(v) : null; }
        static int Int(Dictionary<string, object> p, string k, int def) { object v; return p.TryGetValue(k, out v) && v != null ? Convert.ToInt32(v) : def; }
        static Tab One(Dictionary<string, object> p) { return Ssms.Resolve(Ssms.Tabs(), Str(p, "tab")); }
        static object Ok(params object[] kv) { var d = new Dictionary<string, object>(); for (int i = 0; i < kv.Length; i += 2) d[(string)kv[i]] = kv[i + 1]; return d; }

        public static object Dispatch(string method, Dictionary<string, object> p)
        {
            switch (method)
            {
                case "info": return Info();
                case "list_tabs":
                    return Ui.Run(() => { var am = Ssms.ActiveMoniker(); return Ok("tabs", Ssms.Tabs().Select(t => (object)Ssms.TabInfo(t, t.Moniker == am, false)).ToList()); });
                case "get_connection":
                    return Ui.Run(() => { var t = One(p); var d = Ssms.TabInfo(t, false, true); d["tab"] = t.Id; return (object)d; });
                case "get_code":
                    return Ui.Run(() => { var t = One(p); return Ok("tab", t.Id, "code", Ssms.GetCode(t)); });
                case "set_code":
                case "append_code":
                    {
                        var code = Str(p, "code"); if (code == null) throw new ArgumentException("Missing 'code'.");
                        return Ui.Run(() => { var t = One(p); var len = Ssms.SetCode(t, code, method == "append_code"); return Ok("ok", true, "length", len); });
                    }
                case "rename_tab":
                    { var name = Str(p, "name") ?? ""; return Ui.Run(() => { Ssms.Rename(One(p), name); return Ok("ok", true); }); }
                case "set_database":
                    {
                        var db = Str(p, "database"); if (string.IsNullOrWhiteSpace(db)) throw new ArgumentException("Missing 'database'.");
                        return Ui.Run(() => { var t = One(p); Ssms.SetDatabase(t, db); return Ok("ok", true, "database", Ssms.Database(t)); });
                    }
                case "new_tab": return NewTab(p);
                case "get_modal": return Modal.State();
                case "get_options": return Ui.Run(() => (object)Extras.GetOptions(One(p)));
                case "set_options": return Ui.Run(() => (object)Extras.SetOptions(One(p), Bool(p, "actualPlan"), Bool(p, "clientStatistics")));
                case "get_plan": return Ui.Run(() => { var t = One(p); return Ok("tab", t.Id, "plans", Extras.PlanXmls(t)); });
                case "get_client_statistics": return Ui.Run(() => { var t = One(p); var d = Extras.ClientStats(t); d["tab"] = t.Id; return (object)d; });
                case "estimated_plan": return EstimatedPlan(p);
                case "close_tab": return CloseTab(p);
                case "save_tab": return Ui.Run(() => { var t = One(p); var path = Extras.Save(t, Str(p, "path")); return Ok("saved", true, "path", path); });
                case "list_registered_servers": return Registered.List();
                case "connect_object_explorer": return ConnectOe(p);
                case "open_file": return OpenFile(p);
                case "execute": return Execute(p);
                case "get_results":
                    { var max = Math.Max(1, Int(p, "maxRows", 1000)); return Ui.Run(() => (object)Ssms.Results(One(p), max)); }
                case "cancel_execute":
                    return Ui.Run(() => { Ssms.Cancel(One(p)); return Ok("ok", true); });
                case "confirm": return Confirm.Ask(Str(p, "title") ?? "MCP SSMS", Str(p, "message") ?? "", Int(p, "timeoutSeconds", 60));
                case "set_window_title": return WindowTitle.Set(Str(p, "title") ?? "");
                case "prompt_window_title": return WindowTitle.Prompt();
                default: throw new NotSupportedException("Unknown method: " + method);
            }
        }

        static bool? Bool(Dictionary<string, object> p, string k) { object v; return p.TryGetValue(k, out v) && v != null ? (bool?)Convert.ToBoolean(v) : null; }

        static object EstimatedPlan(Dictionary<string, object> p)
        {
            var expected = Str(p, "expectedCode"); var timeout = Math.Max(1000, Int(p, "timeoutMs", 60000)); string id = null; int before = 0;
            Ui.Run(() => { var t = One(p); id = t.Id; before = Extras.PlanXmls(t).Count; Extras.StartEstimatedPlan(t, expected); return 0; });
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeout)
            {
                Thread.Sleep(400);
                var md = Modal.Describe(); if (md != null && sw.ElapsedMilliseconds > 3000) throw new InvalidOperationException("Waiting on a modal window in SSMS: " + md);
                var plans = Ui.Run(() => Extras.PlanXmls(Ssms.Resolve(Ssms.Tabs(), id)));
                var err = Ui.Run(() => Ssms.Executing(Ssms.Resolve(Ssms.Tabs(), id)));
                if (plans.Count > 0 && !err && (plans.Count != before || sw.ElapsedMilliseconds > 1500)) return Ok("tab", id, "plans", plans);
            }
            throw new TimeoutException("Estimated plan did not appear within " + (timeout / 1000) + " s.");
        }

        static object CloseTab(Dictionary<string, object> p)
        {
            string id = null; var discard = Bool(p, "discard") ?? false;
            Ui.Run(() => { var t = One(p); id = t.Id; Extras.CloseStart(t, discard); return 0; });
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < 6000)
            {
                Thread.Sleep(250);
                var still = Ui.Run(() => Ssms.Tabs().Any(x => x.Id == id));
                if (!still) return Ok("closed", true);
                if (Extras.CloseError != null) throw new InvalidOperationException("Close failed: " + Extras.CloseError);
                if (sw.ElapsedMilliseconds > 1500) { var md = Modal.Describe(); if (md != null) throw new InvalidOperationException("Tab did not close; a modal window is open in SSMS: " + md); }
            }
            throw new TimeoutException("Tab did not close within 6 s.");
        }

        static object Info()
        {
            return Ui.Run(() =>
            {
                var tabs = Ssms.Tabs(); var am = Ssms.ActiveMoniker(); var a = tabs.FirstOrDefault(t => t.Moniker == am);
                object active = a == null ? null : Ok("name", Ssms.TabName(a), "server", Ssms.S(Ssms.Get(Ssms.Get(a.Sc, "Connection"), "ServerName")), "database", Ssms.Database(a));
                return Ok("title", Ssms.MainTitle(), "label", WindowTitle.Label, "tabCount", tabs.Count, "activeTab", active);
            });
        }

        static object ConnectOe(Dictionary<string, object> p)
        {
            var regKey = Str(p, "registeredServer"); if (string.IsNullOrEmpty(regKey)) throw new ArgumentException("Missing 'registeredServer'.");
            bool? trust = null; { object tv; if (p.TryGetValue("trustServerCertificate", out tv) && tv != null) trust = Convert.ToBoolean(tv); }
            var reg = Ui.Run(() => Registered.Find(regKey));
            string err = null, used = null; bool done = false;
            Ui.Post(() =>
            {
                try { used = Registered.ConnectObjectExplorer(reg, trust); }
                catch (Exception e) { err = e.GetBaseException().Message; Log.Write("connect_object_explorer: " + err); }
                finally { done = true; }
            });
            var sw = Stopwatch.StartNew(); Stopwatch modalSince = null;
            while (sw.ElapsedMilliseconds < 30000)
            {
                Thread.Sleep(300);
                if (err != null) throw new InvalidOperationException("Object Explorer did not connect: " + err);
                var md = Modal.Describe();
                if (md == null) { modalSince = null; if (done && sw.ElapsedMilliseconds > 2000) break; }
                else { if (modalSince == null) modalSince = Stopwatch.StartNew(); if (modalSince.ElapsedMilliseconds > 4000) throw new InvalidOperationException("Object Explorer connection is waiting on a modal window in SSMS: " + md); }
            }
            if (!done) throw new TimeoutException("Object Explorer connection did not finish within 30 s.");
            return Ok("connected", true, "server", reg.ServerName, "registeredServer", reg.Path, "method", used);
        }

        // Opens a file with SSMS's own File > Open (tab bound to the file). The broker checks the path and the content first.
        static object OpenFile(Dictionary<string, object> p)
        {
            var path = Str(p, "path"); if (string.IsNullOrEmpty(path)) throw new ArgumentException("Missing 'path'.");
            path = System.IO.Path.GetFullPath(path);
            if (!System.IO.File.Exists(path)) throw new System.IO.FileNotFoundException("File not found: " + path);
            var open = Ui.Run(() => Ssms.Tabs().FirstOrDefault(t => string.Equals(t.Moniker, path, StringComparison.OrdinalIgnoreCase)));
            if (open != null)
                return Ui.Run(() => { Ssms.Activate(open); return Ok("tab", Ssms.TabInfo(open, true, false), "file", path, "bound", true, "alreadyOpen", true); });
            var before = Ui.Run(() => Ssms.Tabs().Select(t => t.Moniker).ToList());
            string openErr = null;
            Ui.Post(() =>
            {
                try { Ssms.OpenFileCommand(path); }
                catch (Exception e) { openErr = e.GetBaseException().Message; Log.Write("open_file: " + openErr); }
            });
            string added = null; var sw = Stopwatch.StartNew(); Stopwatch modalSince = null;
            while (sw.ElapsedMilliseconds < 30000 && added == null)
            {
                Thread.Sleep(200);
                added = Ui.Run(() => Ssms.Tabs().Select(t => t.Moniker).Except(before).FirstOrDefault());
                if (added == null && openErr != null) throw new InvalidOperationException("File did not open: " + openErr);
                if (added == null) { var md = Modal.Describe(); if (md == null) modalSince = null; else if (modalSince == null) modalSince = Stopwatch.StartNew(); if (md != null && modalSince.ElapsedMilliseconds > 2500) throw new InvalidOperationException("File did not open; a modal window is open in SSMS: " + md); }
            }
            if (added == null) throw new TimeoutException("File did not open within 30 s.");
            Thread.Sleep(500);
            var mdAfter = Modal.Describe();
            return Ui.Run(() =>
            {
                var t = Ssms.Tabs().First(x => x.Moniker == added);
                t.Caption = Ssms.S(((dynamic)t.Window).Caption);
                var r = (Dictionary<string, object>)Ok("tab", Ssms.TabInfo(t, true, false), "file", path, "bound", true, "alreadyOpen", false);
                if (mdAfter != null) r["modal"] = mdAfter; // e.g. SSMS asks for a connection for the opened file
                return (object)r;
            });
        }

        static object NewTab(Dictionary<string, object> p)
        {
            var name = Str(p, "name"); var db = Str(p, "database"); var code = Str(p, "code");
            var regKey = Str(p, "registeredServer"); RegServer reg = null; bool? trust = null; { object tv; if (p.TryGetValue("trustServerCertificate", out tv) && tv != null) trust = Convert.ToBoolean(tv); }
            if (!string.IsNullOrEmpty(regKey)) reg = Ui.Run(() => Registered.Find(regKey));
            var before = Ui.Run(() => Ssms.Tabs().Select(t => t.Moniker).ToList()); var prev = Ui.Run(() => Ssms.ActiveMoniker());
            string openErr = null;
            Ui.Post(() =>
            {
                try { if (reg != null) Registered.OpenQuery(reg, db, trust); else Ssms.NewQueryCommand(); }
                catch (Exception e) { openErr = e.GetBaseException().Message; Log.Write("new_tab: " + openErr); }
            });
            string added = null; var sw = Stopwatch.StartNew(); var limit = reg != null ? 60000 : 20000;
            while (sw.ElapsedMilliseconds < limit && added == null)
            {
                Thread.Sleep(200);
                added = Ui.Run(() => Ssms.Tabs().Select(t => t.Moniker).Except(before).FirstOrDefault());
                if (added == null && openErr != null) throw new InvalidOperationException("Tab did not open: " + openErr);
                if (added == null && sw.ElapsedMilliseconds > 2500) { var md = Modal.Describe(); if (md != null) throw new InvalidOperationException("Tab did not open; a modal window is open in SSMS: " + md); }
            }
            if (added == null) throw new TimeoutException("New tab did not open within " + (limit / 1000) + " s (SSMS may be waiting on a connection dialog; the active tab should be connected).");
            Thread.Sleep(300);
            if (reg != null)
            {   // connecting to a registered server is asynchronous: wait until the tab is connected
                bool conn = false; Stopwatch modalSince = null;
                while (sw.ElapsedMilliseconds < limit && !conn)
                {
                    conn = Ui.Run(() => { var x = Ssms.Tabs().FirstOrDefault(y => y.Moniker == added); return x != null && Ssms.Connected(x); });
                    if (!conn) { var md = Modal.Describe(); if (md == null) modalSince = null; else if (modalSince == null) modalSince = Stopwatch.StartNew(); if (md != null && modalSince.ElapsedMilliseconds > 4000) throw new InvalidOperationException("Tab is open (" + added + "), but the connection is waiting on a modal window in SSMS: " + md); Thread.Sleep(300); }
                }
                if (!conn) throw new TimeoutException("Tab is open, but the connection to '" + reg.Path + "' was not established within " + (limit / 1000) + " s (check password/server; tab '" + added + "' was left open).");
            }
            return Ui.Run(() =>
            {
                var tabs = Ssms.Tabs(); var t = tabs.First(x => x.Moniker == added);
                if (code != null) Ssms.SetCode(t, code, false);
                if (!string.IsNullOrEmpty(name)) Ssms.Rename(t, name);
                if (!string.IsNullOrEmpty(db) && reg == null)
                {
                    try { Ssms.SetDatabase(t, db); }
                    catch (Exception e) { throw new InvalidOperationException("Tab is open (" + t.Id + "), but the database could not be set: " + e.GetBaseException().Message); }
                }
                var pt = prev == null ? null : tabs.FirstOrDefault(x => x.Moniker == prev);
                if (pt != null) { try { Ssms.Activate(pt); } catch { } }
                t.Caption = Ssms.S(((dynamic)t.Window).Caption);
                return Ok("tab", Ssms.TabInfo(t, false, false));
            });
        }

        static object Execute(Dictionary<string, object> p)
        {
            var expected = Str(p, "expectedCode"); var timeout = Math.Max(1000, Int(p, "timeoutMs", 120000));
            var sw = Stopwatch.StartNew(); string id = null;
            Ui.Run(() => { var t = One(p); id = t.Id; Ssms.StartExecute(t, expected); return 0; });
            Thread.Sleep(400);
            bool finished = false;
            while (sw.ElapsedMilliseconds < timeout)
            {
                var running = Ui.Run(() => Ssms.Executing(Ssms.Resolve(Ssms.Tabs(), id)));
                if (!running) { finished = true; break; }
                Thread.Sleep(100);
            }
            return Ok("finished", finished, "elapsedMs", (int)sw.ElapsedMilliseconds, "error", null);
        }
    }
}
