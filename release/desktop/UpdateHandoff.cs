using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;

// Only the verified installer can accept a handoff. It must acknowledge the target
// revision before the desktop attempts to stop anything. Closing alone never consents.
internal sealed class UpdateHandoff : IDisposable {
    internal const string Flag="--desktop-update";
    readonly string key=Guid.NewGuid().ToString("N");
    readonly EventWaitHandle ready, proceed, cancel;
    Process installer;

    static string Name(string id, string signal) { return @"Local\SCIAuto.Update."+id+"."+signal; }
    internal UpdateHandoff() {
        ready=new EventWaitHandle(false,EventResetMode.ManualReset,Name(key,"ready"));
        proceed=new EventWaitHandle(false,EventResetMode.ManualReset,Name(key,"proceed"));
        cancel=new EventWaitHandle(false,EventResetMode.ManualReset,Name(key,"cancel"));
    }
    static int Revision(string tag) {
        var m=Regex.Match(tag??"",@"\Av1\.0\.0-r([1-9][0-9]{0,5})\z");
        return m.Success ? int.Parse(m.Groups[1].Value) : 0;
    }
    internal static bool Valid(string[] args,string expected) {
        int pid;
        return args.Length==6 && args[0]==Flag && args[1]==expected &&
            Revision(args[2])>0 && Revision(args[1])>Revision(args[2]) &&
            Regex.IsMatch(args[3],@"\A[0-9a-f]{40}\z") && Regex.IsMatch(args[4],@"\A[0-9a-f]{32}\z") &&
            int.TryParse(args[5],out pid) && pid>0 && pid.ToString()==args[5];
    }
    internal void Prepare(string file,string target,string current,string commit) {
        int pid;
        using (var parent=Process.GetCurrentProcess()) pid=parent.Id;
        var args=new[]{Flag,target,current,commit,key,pid.ToString()};
        if (!Valid(args,target)) throw new InvalidDataException("更新版本不匹配。");
        installer=Process.Start(new ProcessStartInfo(file,String.Join(" ",args)) {
            WorkingDirectory=Path.GetDirectoryName(file),UseShellExecute=true
        });
        var watch=Stopwatch.StartNew();
        while (installer!=null && !installer.HasExited && watch.ElapsedMilliseconds<45000)
            if (ready.WaitOne(100)) break;
        if (!Ready)
            throw new IOException("新版安装程序未确认就绪。");
    }
    bool committed;
    internal bool Ready { get { return installer!=null && ready.WaitOne(0) && !installer.HasExited; } }
    internal void Commit() {
        if (!Ready || !proceed.Set()) throw new IOException("安装程序已退出。");
        committed=true;
    }
    internal static bool Receive(string[] args,string expected,string installed,Action verify) {
        if (!Valid(args,expected)) return false;
        string id=args[4];
        using (var parent=Process.GetProcessById(int.Parse(args[5])))
        using (var notify=EventWaitHandle.OpenExisting(Name(id,"ready")))
        using (var stop=EventWaitHandle.OpenExisting(Name(id,"cancel")))
        using (var start=EventWaitHandle.OpenExisting(Name(id,"proceed"))) {
            if (!String.Equals(parent.MainModule.FileName,installed,StringComparison.OrdinalIgnoreCase)) return false;
            verify();
            notify.Set();
            if (WaitHandle.WaitAny(new WaitHandle[]{stop,start},120000)!=1) return false;
            if (!parent.WaitForExit(30000)) throw new TimeoutException("原工作台仍在运行，未写入更新。");
            return true;
        }
    }
    public void Dispose() {
        if (!committed) cancel.Set();
        if (installer!=null) {
            if (!committed) installer.WaitForExit(3000);
            installer.Dispose();
        }
        ready.Dispose(); proceed.Dispose(); cancel.Dispose();
    }
}
