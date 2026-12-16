// Vstopne točke: MEF poslušalec besedilnih pogledov (registrira poglede, zažene Host) in AsyncPackage (samodejni zagon ob zagonu SSMS).
using System;
using System.ComponentModel.Composition;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Threading;
using Microsoft.VisualStudio.Shell;
using Microsoft.VisualStudio.Text.Editor;
using Microsoft.VisualStudio.Utilities;
using Task = System.Threading.Tasks.Task;

[assembly: System.Reflection.AssemblyVersion("0.3.11.0")]

namespace McpSsms
{
    [Export(typeof(IWpfTextViewCreationListener))]
    [ContentType("text")]
    internal sealed class ViewListener : IWpfTextViewCreationListener
    {
        public void TextViewCreated(IWpfTextView textView)
        {
            try
            {
                if (Ui.Captured == null) Ui.Captured = Dispatcher.CurrentDispatcher;
                Views.Register(textView);
                Boot.Start();
            }
            catch (Exception e) { Log.Write("TextViewCreated: " + e); }
        }
    }

    internal static class Boot
    {
        static int _n;
        public static void Start()
        {
            if (Interlocked.Exchange(ref _n, 1) != 0) return;
            Host.EnsureStarted();
            Ui.Post(() => { try { WindowTitle.Init(); } catch (Exception e) { Log.Write("WindowTitle.Init: " + e.GetBaseException().Message); } });
        }
    }

    [Guid(McpSsmsPackage.PackageGuid)]
    public sealed class McpSsmsPackage : AsyncPackage
    {
        public const string PackageGuid = "6b7a0c1e-52d3-4b08-9f1a-2c4d8e7a9b30";
        protected override async Task InitializeAsync(CancellationToken cancellationToken, IProgress<ServiceProgressData> progress)
        {
            await JoinableTaskFactory.SwitchToMainThreadAsync(cancellationToken);
            if (Ui.Captured == null) Ui.Captured = Dispatcher.CurrentDispatcher;
            Boot.Start();
        }
    }
}
