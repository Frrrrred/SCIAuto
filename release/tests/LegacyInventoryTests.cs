// Bind the real plan DTO to fixture-only paths, without running setup or probing services.
using System;
using System.IO;
using System.Reflection;
using System.Text;

internal static class LegacyInventoryTests {
    static void Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        string folder = args[0];
        string root = Path.Combine(folder,"Programs","SCIAuto");
        string state = Path.Combine(folder,"SCIAuto","state");
        string profile = Path.Combine(state,"setup-profile.json");
        var plan = new UninstallPlan {
            Root=root, State=state, Projects=Path.Combine(folder,"projects"),
            ActiveEnvironment=Path.Combine(folder,"SCIAuto","venv"),
            Preserved=new string[0], Options=new UninstallOption[0]
        };
        typeof(UninstallPlan).GetField("standardState",BindingFlags.Instance | BindingFlags.NonPublic)
            .SetValue(plan,args[1]!="custom");
        using (var input = File.OpenRead(Path.Combine(root,"sciauto-1.0.0-py3-none-any.whl")))
            plan.Files.Add(new RemovalFile(root,"sciauto-1.0.0-py3-none-any.whl","app",input));
        if (File.Exists(profile))
            using (var input = File.OpenRead(profile)) plan.Profile=new RemovalFile(state,"setup-profile.json","profile",input);
        if (args[1]=="project") plan.Projects = Path.Combine(folder,"SCIAuto","backups");
        if (args[1]=="slashes") plan.Projects = Path.Combine(folder,"SCIAuto","backups").Replace('\\','/');
        if (args[1]=="no-index") plan.Files.Clear();
        if (args[1]=="existing") plan.Options=new[]{
            new UninstallOption { Id="pkg-rollback", Deep=true, Unavailable="保留回滚资料",
                RetainedBytes=300, Path=Path.Combine(state,"rollback") },
            new UninstallOption { Id="venv-abcdefgh", Deep=true, Path=Path.Combine(state,
                "python-recovered-abcdefgh","venv-0123456789abcdef") }
        };
        if (args[1]=="external") plan.ActiveEnvironment=Path.Combine(folder,"unrelated","venv");
        if (args[1]=="invalid") plan.ActiveEnvironment="not-a-path\r\nfalse-positive";
        var options=plan.Options;
        string summary=LegacyInventory.Summary(plan);
        if ((args[1]=="no-index" ? plan.Files.Count!=0 : plan.Files.Count!=1 || plan.Files[0].Group!="app") ||
            options!=plan.Options ||
            plan.Leftovers.Count!=0 || plan.RetiredFolders.Count!=0 || plan.RemovedBytes!=0)
            throw new Exception("the informational scan mutated the removal plan");
        Console.Write(summary);
    }
}
