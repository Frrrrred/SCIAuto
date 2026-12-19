using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

internal static partial class GitHubReleaseCli {
    static void Assert(bool value) { if (!value) throw new Exception("transport contract"); }

    static int Fake(string[] args) {
        if (args[0]=="timeout") { Thread.Sleep(10000); return 0; }
        if (args[0]=="overflow") { Console.Write(new string('x',1024*1024)); return 0; }
        if (args[0]=="error") { Console.Error.Write("fixture"); Console.Write("partial"); return 1; }
        if (args[0]=="empty") return 0;
        Console.Error.Write(new string('w',120000));
        Console.Write("{\"tag_name\":\"v1.0.0-r19\"}");
        return 0;
    }

    public static int Main(string[] args) {
        if (args.Length!=0) return Fake(args);
        string exe=System.Reflection.Assembly.GetExecutingAssembly().Location;
        Assert(!SignedProgram.PublishedBy(exe,"GitHub, Inc"));
        Environment.SetEnvironmentVariable("GH_CONFIG_DIR","not-a-config");
        Environment.SetEnvironmentVariable("GH_HOST","wrong.example");
        var spec=Request(exe);
        Assert(!spec.UseShellExecute && spec.CreateNoWindow && spec.FileName==exe);
        Assert(spec.Arguments=="api --hostname github.com --method GET repos/Frrrrred/SCIAuto/releases/latest");
        Assert(!spec.EnvironmentVariables.ContainsKey("GH_CONFIG_DIR") && !spec.EnvironmentVariables.ContainsKey("GH_HOST"));
        Assert(spec.EnvironmentVariables["GH_PROMPT_DISABLED"]=="1");
        Assert(Encoding.UTF8.GetString(Run(spec,5000))=="{\"tag_name\":\"v1.0.0-r19\"}");
        foreach (var mode in new[]{"overflow","empty","error","timeout"}) {
            spec=Request(exe);
            spec.Arguments=mode;
            byte[] result=Run(spec,mode=="timeout" ? 200 : 5000);
            if (mode=="empty" || mode=="overflow") Assert(result!=null && result.Length==0);
            else Assert(result==null);
        }
        Console.WriteLine("host transport OK");
        return 0;
    }
}
