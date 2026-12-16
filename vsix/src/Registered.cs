// Registered Servers: seznam in odpiranje novega taba, povezanega na registriran strežnik. Gesla ostanejo v SSMS (se ne vrnejo in ne logirajo).
using System;
using System.Collections;
using System.Collections.Generic;
using System.Data.Common;
using System.Linq;
using System.Reflection;

namespace McpSsms
{
    internal sealed class RegServer
    {
        public object Obj; public string Name, ServerName, Group, Description, User; public int Auth; public bool HasPassword; public string Database, Encrypt, Trust;
        public string Path { get { return string.IsNullOrEmpty(Group) ? Name : Group + "\\" + Name; } }
    }

    internal static class Registered
    {
        const string DbEngineGuid = "8c91a03d-f9b4-46c0-a305-b5dcc79ff907";

        static object Store()
        {
            var t = Ssms.Find("Microsoft.SqlServer.Management.RegisteredServers.RegisteredServersStore");
            if (t == null) throw new InvalidOperationException("RegisteredServersStore ni na voljo v tej verziji SSMS.");
            var p = t.GetProperty("LocalFileStore", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
            var s = p != null ? p.GetValue(null) : t.GetMethod("get_LocalFileStore", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic).Invoke(null, null);
            if (s == null) throw new InvalidOperationException("Lokalni store registriranih strežnikov je prazen.");
            return s;
        }

        static IEnumerable<object> Items(object coll) { var e = coll as IEnumerable; if (e == null) yield break; foreach (var o in e) yield return o; }

        static void Walk(object group, string path, List<RegServer> acc)
        {
            foreach (var g in Items(Ssms.Get(group, "ServerGroups")))
            {
                var name = Ssms.S(Ssms.Get(g, "Name"));
                Walk(g, string.IsNullOrEmpty(path) ? name : path + "\\" + name, acc);
            }
                foreach (var rs in Items(Ssms.Get(group, "RegisteredServers")))
                {
                    var r = new RegServer { Obj = rs, Name = Ssms.S(Ssms.Get(rs, "Name")), ServerName = Ssms.S(Ssms.Get(rs, "ServerName")), Group = path, Description = Ssms.S(Ssms.Get(rs, "Description")) };
                    r.Auth = Ssms.TryGet(() => Convert.ToInt32(Ssms.Get(rs, "AuthenticationType")), 0);
                    try
                    {
                        var b = new DbConnectionStringBuilder { ConnectionString = Ssms.S(Ssms.Get(rs, "ConnectionString")) ?? "" };
                        object v;
                        if (b.TryGetValue("User ID", out v) || b.TryGetValue("UID", out v)) r.User = Convert.ToString(v);
                        if (b.TryGetValue("Password", out v) || b.TryGetValue("PWD", out v)) r.HasPassword = !string.IsNullOrEmpty(Convert.ToString(v));
                        if (b.TryGetValue("Encrypt", out v)) r.Encrypt = Convert.ToString(v);
                        if (b.TryGetValue("TrustServerCertificate", out v)) r.Trust = Convert.ToString(v);
                        if (b.TryGetValue("Initial Catalog", out v) || b.TryGetValue("Database", out v)) r.Database = Convert.ToString(v);
                    }
                    catch { }
                    acc.Add(r);
                }
        }

        public static List<RegServer> All()
        {
            var acc = new List<RegServer>();
            var store = Store();
            // Database Engine korenska skupina: store.ServerGroups -> "Database Engine Server Group" (ime je lokalizirano) -> ostalo
            foreach (var g in Items(Ssms.Get(store, "ServerGroups")))
            {
                var st = Ssms.S(Ssms.Get(g, "ServerType"));
                if (st != null && st.IndexOf("DatabaseEngine", StringComparison.OrdinalIgnoreCase) < 0) continue;
                Walk(g, "", acc);
            }
            return acc;
        }

        public static object List()
        {
            return Ui.Run(() =>
            {
                var l = All().Select(r => (object)new Dictionary<string, object> {
                    { "name", r.Name }, { "path", r.Path }, { "group", r.Group }, { "server", r.ServerName }, { "description", r.Description },
                    { "authentication", r.Auth == 0 ? "windows" : r.Auth == 1 ? "sql" : "other(" + r.Auth + ")" }, { "user", r.User }, { "defaultDatabase", r.Database }, { "savedPassword", r.HasPassword }, { "encrypt", r.Encrypt }, { "trustServerCertificate", r.Trust } }).ToList();
                return (object)new Dictionary<string, object> { { "servers", l } };
            });
        }

        public static RegServer Find(string key)
        {
            var all = All();
            var m = all.Where(r => string.Equals(r.Path, key, StringComparison.OrdinalIgnoreCase)).ToList();
            if (m.Count == 0) m = all.Where(r => string.Equals(r.Name, key, StringComparison.OrdinalIgnoreCase)).ToList();
            if (m.Count == 0) m = all.Where(r => string.Equals(r.ServerName, key, StringComparison.OrdinalIgnoreCase)).ToList();
            if (m.Count == 0) throw new ArgumentException("Registriran strežnik '" + key + "' ne obstaja (poglej list_registered_servers).");
            if (m.Count > 1) throw new ArgumentException("Ime '" + key + "' ni enolično: " + string.Join(", ", m.Select(x => x.Path)) + ". Podaj pot skupina\\ime.");
            return m[0];
        }

        // Ustvari povezan prazen query tab (kliči na UI niti). Geslo gre samo v SSMS.
        public static void OpenQuery(RegServer r, string database, bool? trustCert)
        {
            if (r.Auth == 1 && !r.HasPassword) throw new InvalidOperationException("Registriran strežnik '" + r.Path + "' uporablja SQL prijavo brez shranjenega gesla; SSMS bi zahteval vnos gesla.");
            var uiT = Ssms.Find("Microsoft.SqlServer.Management.Smo.RegSvrEnum.UIConnectionInfo");
            var sfT = Ssms.Find("Microsoft.SqlServer.Management.UI.VSIntegration.Editors.ScriptFactory");
            var stT = Ssms.Find("Microsoft.SqlServer.Management.UI.VSIntegration.Editors.ScriptType");
            if (uiT == null || sfT == null || stT == null) throw new InvalidOperationException("API za odpiranje povezanega taba ni najden.");
            var cs = Ssms.S(Ssms.Get(r.Obj, "ConnectionString")) ?? "";
            var b = new DbConnectionStringBuilder { ConnectionString = cs };
            object v;
            var ui = Activator.CreateInstance(uiT);
            Action<string, object> set = (n, val) => { var p = uiT.GetProperty(n); if (p != null && p.CanWrite) p.SetValue(ui, val); };
            if (Ssms.Get(ui, "ServerType") is Guid && (Guid)Ssms.Get(ui, "ServerType") == Guid.Empty) set("ServerType", new Guid(DbEngineGuid));
            set("ServerName", r.ServerName);
            set("AuthenticationType", r.Auth);
            if (r.Auth == 1)
            {
                set("UserName", r.User);
                if (b.TryGetValue("Password", out v) || b.TryGetValue("PWD", out v)) set("Password", Convert.ToString(v));
            }
            var otherParams = Ssms.S(Ssms.Get(r.Obj, "OtherParams")); if (!string.IsNullOrEmpty(otherParams)) set("OtherParams", otherParams);
            var ad = Ssms.S(Ssms.Get(r.Obj, "ActiveDirectoryUserId")); if (r.Auth > 1 && !string.IsNullOrEmpty(ad)) set("UserName", ad);
            var opts = Ssms.Get(ui, "AdvancedOptions") as System.Collections.Specialized.NameValueCollection;
            var db = !string.IsNullOrEmpty(database) ? database : r.Database;
            if (opts != null)
            {
                if (!string.IsNullOrEmpty(db)) opts["DATABASE"] = db;
                if (b.TryGetValue("Encrypt", out v)) opts["ENCRYPT_CONNECTION"] = Convert.ToString(v);
                if (b.TryGetValue("TrustServerCertificate", out v)) opts["TRUST_SERVER_CERTIFICATE"] = Convert.ToString(v);
                if (trustCert.HasValue) opts["TRUST_SERVER_CERTIFICATE"] = trustCert.Value ? "True" : "False";
                if (b.TryGetValue("Connect Timeout", out v) || b.TryGetValue("Connection Timeout", out v)) opts["CONNECT_TIMEOUT"] = Convert.ToString(v);
            }
            var sf = sfT.GetProperty("Instance", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic).GetValue(null);
            var sql = Enum.Parse(stT, "Sql");
            var m = sfT.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)
                .FirstOrDefault(x => x.Name == "CreateNewBlankScript" && x.GetParameters().Length == 3 && x.GetParameters()[1].ParameterType == uiT);
            if (m == null) throw new MissingMethodException("ScriptFactory.CreateNewBlankScript(ScriptType, UIConnectionInfo, IDbConnection)");
            m.Invoke(sf, new object[] { sql, ui, null });
        }
    }
}
