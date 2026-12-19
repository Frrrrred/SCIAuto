using System;
using System.IO;

internal static class MigrationBridgeTests {
    static int Main(string[] args) {
        Console.OutputEncoding = new System.Text.UTF8Encoding(false);
        string root = Environment.CurrentDirectory;
        var plan = new UninstallPlan { Root = root, State = Path.Combine(root, "本地 state") };
        string wheel = "sciauto-1.0.0-py3-none-any.whl";
        if (File.Exists(wheel)) {
            var file = RemovalFile.Read(root, wheel, args[0] == "foreign" ? "cache" : "app");
            plan.Files.Add(file);
            if (args[0] == "duplicate") plan.Files.Add(file);
            if (args[0] == "changed") File.AppendAllText(wheel, "changed");
        }
        if (File.Exists(ManagedPython.ArchiveName))
            plan.Files.Add(RemovalFile.Read(root, ManagedPython.ArchiveName, "app"));
        try {
            var text = MigrationBridge.Run(plan, args[1], args[2], args[3], args[4]);
            Console.WriteLine("OK " + text);
            return 0;
        } catch (IOException ex) {
            Console.WriteLine("BLOCKED " + ex.Message);
            return 2;
        }
    }
}
