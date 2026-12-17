using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;

internal static class LoopbackProbeTests {
    static void Check(bool ok, string name) {
        if (!ok) throw new Exception("Loopback discovery: " + name);
    }

    static void CheckSelection(string dir) {
        var cc = Path.Combine(dir, "cc_switch.exe");
        var python = Path.Combine(dir, "python.exe");
        var lookalike = Path.Combine(dir, "not-cc-switch.exe");
        foreach (var path in new[] {cc, python, lookalike}) File.WriteAllText(path, "");
        var bridge = Path.Combine(dir, "host-pair-daemon.json");
        var local = Path.Combine(dir, "local-server.json");
        File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"1234\"}");
        File.WriteAllText(local, "{\"pid\":52,\"started\":\"1234\",\"port\":37602,\"venvPython\":\"wrong.exe\"}");
        var owners = new Dictionary<int, int> {
            {37600, 50}, {37601, 51}, {37602, 52}, {37603, 52}, {37604, 53}, {37605, 50}, {37606, 54}
        };
        Func<int, LoopbackEndpoint> identity = pid => new LoopbackEndpoint {
            Pid = pid, Started = 1234, Program = pid == 50 ? cc : pid == 53 ? lookalike : python
        };
        var candidates = new HashSet<int> {50, 53};
        Func<List<LoopbackEndpoint>> scan = () => LoopbackProbe.SelectTargets(dir, owners, candidates, identity);
        var found = scan();
        Check(found.Count == 4, "ignore unrelated apps, unregistered Python and unrecorded web port");
        Check(found.Count(e => e.Kind == "cc" && e.Program == cc && (e.Port == 37600 || e.Port == 37605)) == 2,
              "keep all CC Switch choices");
        Check(found.Any(e => e.Kind == "bridge" && e.Port == 37601 && e.Pid == 51), "dynamic bridge port");
        Check(found.Any(e => e.Kind == "local" && e.Port == 37602 && e.Program == python), "actual Python path");
        cc = Path.Combine(dir, "CC-Switch.EXE");
        File.WriteAllText(cc, "");
        Check(scan().Count(e => e.Kind == "cc" && e.Program == cc) == 2, "hyphenated CC Switch name");
        owners[37607] = 51;
        Check(!scan().Any(e => e.Kind == "bridge"), "multiple bridge ports are ambiguous");
        Check(!LoopbackProbe.StillOwns(found.Single(e => e.Kind == "bridge"), owners, identity), "legacy ports changed");
        Action<string> writePort = port => File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"1234\",\"port\":" + port + "}");
        writePort("37607");
        var recorded = scan().Single(e => e.Kind == "bridge");
        Check(recorded.Port == 37607 && LoopbackProbe.StillOwns(recorded, owners, identity), "match recorded bridge, ignore gateway");
        writePort("37601");
        Check(!LoopbackProbe.StillOwns(recorded, owners, identity), "changed recorded port");
        File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"1235\",\"port\":37607}");
        Check(!LoopbackProbe.StillOwns(recorded, owners, identity), "changed recorded process");
        owners.Remove(37601);
        foreach (string invalid in new[] { "null", "false", "\"37607\"", "37607.0", "-1", "0", "65536", "37601", "37602" }) {
            writePort(invalid);
            Check(!scan().Any(e => e.Kind == "bridge"), "invalid or mismatched bridge port " + invalid);
            Check(!LoopbackProbe.StillOwns(recorded, owners, identity), "lost exact port proof");
        }
        File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"1234\"}");
        Check(!LoopbackProbe.StillOwns(recorded, owners, identity), "never downgrade from recorded to inferred");
        Check(scan().Single(e => e.Kind == "bridge").Port == 37607, "rebound bridge");
        File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"1233\"}");
        File.WriteAllText(local, "{\"pid\":52,\"started\":\"1234\",\"port\":37604}");
        Check(scan().All(e => e.Kind == "cc"), "stale PID and changed port rejected");
        File.WriteAllText(bridge, "{\"pid\":\"51\",\"started\":\"1234\"}");
        File.WriteAllText(local, "{");
        Check(scan().Count == 2, "malformed records must not break CC discovery");
        File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"001234\"}");
        Check(scan().Count == 2, "use the exact FILETIME string written by the process recorder");
        File.WriteAllText(bridge, "{\"pid\":51,\"started\":\"1234\"}");
        File.WriteAllText(local, "{\"pid\":51,\"started\":\"1234\",\"port\":37607}");
        Check(scan().Count == 2, "conflicting service claims");
        candidates.Remove(50);
        Check(scan().Count == 0, "unrecognized listener owner");
        Check(!LoopbackProbe.SafeFile(python + ":data"), "alternate data stream");
        Check(!LoopbackProbe.SafeFile(Path.Combine(dir, "..", Path.GetFileName(dir), "python.exe")), "traversal");
        Check(LoopbackProbe.SafeFile(python), "accept ordinary local programs");
        Check(!LoopbackProbe.SafeFile(@"\\example.invalid\share\python.exe"), "UNC rejected before access");
        Check(!LoopbackProbe.SafeFile("python.exe"), "no relative programs");
        Check(!LoopbackProbe.SafeFile(dir), "no directory programs");
    }

    static void CheckRedirect(string dir) {
        var scripts = Directory.CreateDirectory(Path.Combine(dir, "venv", "Scripts"));
        var launcher = Path.Combine(scripts.FullName, "python.exe");
        var cfg = Path.Combine(scripts.Parent.FullName, "pyvenv.cfg");
        File.WriteAllText(launcher, "");
        File.WriteAllText(cfg, "home = " + dir + "\ninclude-system-site-packages = false\n");
        File.WriteAllText(Path.Combine(dir, "local-server.json"),
            "{\"pid\":71,\"started\":\"1200\",\"port\":40506,\"venvPython\":\"" + launcher.Replace("\\","\\\\") + "\"}");
        var owner = new Dictionary<int,int> { {40506, 72} };
        var parent = new LoopbackEndpoint { Pid = 71, Started = 1200, Program = launcher };
        var child = new LoopbackEndpoint { Pid = 72, ParentPid = 71, Started = 1210, Program = Path.Combine(dir, "python.exe") };
        Func<int,LoopbackEndpoint> identity = pid => pid == 71 ? parent : pid == 72 ? child : null;
        Func<List<LoopbackEndpoint>> scan = () => LoopbackProbe.SelectTargets(dir, owner, new HashSet<int>(), identity);
        var target = scan().Single();
        Check(target.Pid == 72 && target.Port == 40506 && target.Program == child.Program && target.Started == 1210,
              "venv launcher redirects to actual listener program");
        Check(LoopbackProbe.StillOwns(target, owner, identity), "unchanged venv");
        parent.Started++;
        Check(!LoopbackProbe.StillOwns(target, owner, identity), "reused launcher PID");
        parent.Started--;
        child.ParentPid = 70;
        Check(scan().Count == 0, "unrelated Python listener");
        child.ParentPid = 71;
        child.Started = 1199;
        Check(scan().Count == 0, "child predates launcher");
        child.Started = 1210;
        File.WriteAllText(cfg, "home = " + scripts.FullName);
        Check(!LoopbackProbe.StillOwns(target, owner, identity), "changed interpreter");
        File.WriteAllText(cfg, "home = " + dir + "\nhome = " + dir);
        Check(scan().Count == 0, "ambiguous venv home");
    }

    internal static void CheckRecords() {
        var dir = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), "SCIAuto test " + Guid.NewGuid().ToString("N")));
        try { CheckSelection(dir.FullName); CheckRedirect(dir.FullName); }
        finally { dir.Delete(true); }
    }

    internal static void Run() {
        CheckRecords();
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        try {
            var port = ((IPEndPoint)listener.LocalEndpoint).Port;
            using (var self = Process.GetCurrentProcess()) {
                Check(LoopbackProbe.Owners()[port] == self.Id, "IPv4 listener ownership and byte order");
                var native = LoopbackProbe.Identity(self.Id);
                Check(native != null, "read identity of running executable on a fixed local drive");
                Check(native.Started == self.StartTime.ToUniversalTime().ToFileTimeUtc(), "process FILETIME");
                Check(String.Equals(native.Program, self.MainModule.FileName, StringComparison.OrdinalIgnoreCase),
                      "absolute program path");
                Check(native.ParentPid > 0 && native.ParentPid != self.Id, "direct parent PID from process handle");
                Check(!LoopbackProbe.StillOwns(new LoopbackEndpoint {
                    Kind = "cc", Pid = self.Id, Port = port, Started = 1, Program = self.MainModule.FileName
                }), "mismatched creation time");
            }
        } finally { listener.Stop(); }
        Check(!LoopbackProbe.Connect(0) && !LoopbackProbe.Connect(65536), "reject invalid ports");
    }
}
