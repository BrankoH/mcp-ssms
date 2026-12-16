// Dnevnik VSIX odjemalca: %LOCALAPPDATA%\McpSsms\vsix-<pid>.log (se okrni pri 2 MB).
using System;
using System.Diagnostics;
using System.IO;

namespace McpSsms
{
    internal static class Log
    {
        static readonly object Gate = new object();
        static readonly string Path_ = System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "McpSsms", "vsix-" + Process.GetCurrentProcess().Id + ".log");

        public static void Write(string s)
        {
            try
            {
                lock (Gate)
                {
                    Directory.CreateDirectory(System.IO.Path.GetDirectoryName(Path_));
                    var fi = new FileInfo(Path_);
                    if (fi.Exists && fi.Length > 2_000_000) File.Delete(Path_);
                    File.AppendAllText(Path_, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + s + Environment.NewLine);
                }
            }
            catch { }
        }
    }
}
