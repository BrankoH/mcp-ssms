// Pipe client to the broker: connection, handshake (hello), receiving requests, responses. Protocol: broker/docs/protocol.md.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace McpSsms
{
    internal static class Host
    {
        const int Protocol = 1;
        static int _started;
        static readonly SemaphoreSlim WriteLock = new SemaphoreSlim(1, 1);
        static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue, RecursionLimit = 200 };
        static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);

        public static string PipeName { get { return Environment.GetEnvironmentVariable("MCP_SSMS_PIPE") ?? ("mcp-ssms-" + Environment.UserName); } }
        public static string ExtVersion { get { return typeof(Host).Assembly.GetName().Version.ToString(); } }

        public static void EnsureStarted()
        {
            if (Interlocked.Exchange(ref _started, 1) != 0) return;
            Log.Write("Host start, pipe=" + PipeName + " ext=" + ExtVersion);
            var t = new Thread(Loop) { IsBackground = true, Name = "McpSsms pipe" };
            t.Start();
        }

        static void Loop()
        {
            while (true)
            {
                try { RunOnce().GetAwaiter().GetResult(); }
                catch (TimeoutException) { }
                catch (Exception e) { Log.Write("pipe error: " + e.GetType().Name + " " + e.Message); }
                Thread.Sleep(5000);
            }
        }

        // Shared secret with the broker (%LOCALAPPDATA%\McpSsms\pipe.key, created by the broker); without it the broker rejects hello.
        static string PipeKey()
        {
            try
            {
                var p = System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "McpSsms", "pipe.key");
                return System.IO.File.Exists(p) ? System.IO.File.ReadAllText(p).Trim() : "";
            }
            catch { return ""; }
        }

        static async Task RunOnce()
        {
            using (var pipe = new NamedPipeClientStream(".", PipeName, PipeDirection.InOut, PipeOptions.Asynchronous))
            {
                await Task.Run(() => pipe.Connect(3000));
                Log.Write("connected to broker");
                var reader = new StreamReader(pipe, Utf8);
                await Send(pipe, new Dictionary<string, object>
                {
                    { "type", "hello" }, { "protocol", Protocol }, { "pid", Process.GetCurrentProcess().Id },
                    { "ssmsVersion", Ssms.SsmsVersion() }, { "extVersion", ExtVersion },
                    { "title", Ssms.TryGet(() => Ssms.MainTitle(), "") }, { "label", WindowTitle.Label }, { "key", PipeKey() },
                });
                string line;
                while ((line = await reader.ReadLineAsync()) != null)
                {
                    if (line.Trim().Length == 0) continue;
                    Dictionary<string, object> m;
                    try { m = Json.DeserializeObject(line) as Dictionary<string, object>; } catch (Exception e) { Log.Write("invalid frame: " + e.Message); continue; }
                    if (m == null) continue;
                    var type = m.ContainsKey("type") ? m["type"] as string : null;
                    if (type == "request") { var mm = m; var p = pipe; var _ = Task.Run(() => HandleRequest(p, mm)); }
                    else if (type == "welcome") Log.Write("welcome, instanceId=" + (m.ContainsKey("instanceId") ? m["instanceId"] : "?"));
                    else if (type == "error") Log.Write("broker error: " + (m.ContainsKey("message") ? m["message"] : "?"));
                }
                Log.Write("connection to broker closed");
            }
        }

        static async Task HandleRequest(NamedPipeClientStream pipe, Dictionary<string, object> m)
        {
            var id = m["id"]; var method = m["method"] as string;
            var prm = m.ContainsKey("params") ? m["params"] as Dictionary<string, object> : null; if (prm == null) prm = new Dictionary<string, object>();
            var sw = Stopwatch.StartNew();
            try
            {
                var result = Ops.Dispatch(method, prm);
                Log.Write(method + " ok (" + sw.ElapsedMilliseconds + " ms)");
                await Send(pipe, new Dictionary<string, object> { { "type", "response" }, { "id", id }, { "result", result } });
            }
            catch (Exception e)
            {
                var ex = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                Log.Write(method + " error: " + ex.GetType().Name + " " + ex.Message);
                try { await Send(pipe, new Dictionary<string, object> { { "type", "response" }, { "id", id }, { "error", new Dictionary<string, object> { { "code", -1 }, { "message", ex.Message } } } }); } catch (Exception e2) { Log.Write("response not sent: " + e2.Message); }
            }
        }

        public static async Task Send(PipeStream pipe, object obj)
        {
            var bytes = Utf8.GetBytes(Json.Serialize(obj) + "\n");
            await WriteLock.WaitAsync();
            try { await pipe.WriteAsync(bytes, 0, bytes.Length); await pipe.FlushAsync(); }
            finally { WriteLock.Release(); }
        }
    }
}
