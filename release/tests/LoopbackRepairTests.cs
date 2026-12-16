using System;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class LoopbackRepairTests {
    static void Check(bool condition, string message) {
        if (!condition) throw new Exception(message);
    }

    [STAThread]
    static void Main() {
        LoopbackProbeTests.Run();
        CheckDocker();
        var cc = new LoopbackEndpoint { Kind = "cc", Port = 39123, Pid = 123, Started = 456,
                                       Program = @"D:\应用\team's (lab)\cc-switch.exe" };
        int prompts = 0, writes = 0;
        bool same = true, reachable = false, approved = false;
        var repair = new LoopbackRepair(e => same, port => reachable, req => { writes++; return 0; });
        var exact = LoopbackRepair.Plan(cc, null);
        Func<string,bool> ask = message => {
            Check(message.Contains(cc.Program) && message.Contains("39123") && message.Contains("127.0.0.1"), "preview");
            prompts++;
            return approved;
        };
        Check(exact.scope == "39123", "never widen CC");
        Check(repair.Apply(exact, ask) == 17 && prompts == 1 && writes == 0, "refuse");
        approved = true;
        same = false;
        Check(repair.Apply(exact, ask) == 11 && prompts == 1 && writes == 0, "stale PID");
        same = true; reachable = true;
        Check(repair.Apply(exact, ask) == 10 && prompts == 1 && writes == 0, "already healthy");
        reachable = false;
        Check(repair.Apply(exact, msg => { same = false; return true; }) == 11 && writes == 0, "changed during prompt");
        same = true;
        Check(repair.Apply(exact, ask) == 0 && writes == 1, "approved once");
        Check(new LoopbackRepair(e => true, port => false, req => 10).Apply(exact, ask) == 20,
              "elevated connectivity alone is not success");
        exact.name = "SCIAuto.Loopback.v1." + new string('b', 64);
        Check(repair.Remove(exact, msg => false) == 17 && writes == 1, "no silent rollback");
        same = false;
        Check(repair.Remove(exact, ask) == 0 && writes == 2, "undo after app exit");
        Check(LoopbackRepair.Plan(cc, "1024-65534") == null, "reject broad CC exception");
        Check(LoopbackRuntime.Find(Environment.CurrentDirectory, cc.Program) == null, "no arbitrary program execution");
        var cmd = LoopbackPolicy.Command(exact);
        Check(cmd.Length < 32000 && !cmd.Contains(cc.Program), "bounded encoded command");
        CheckPortRollback();
        using (var form = new LoopbackDialog(Environment.CurrentDirectory, null)) {
            form.CreateControl();
            Check(form.AcceptButton == null, "no default approval");
            Check(form.Controls.Find("apply", true).Length == 1 && !form.Controls.Find("apply", true)[0].Enabled, "default deny");
            form.Fit(new System.Drawing.Rectangle(0, 0, form.Width, form.Height - 35));
            Check(form.Controls.Find("apply", true)[0].Bottom <= form.ClientSize.Height, "short screen actions");
            string image = Environment.GetEnvironmentVariable("SCIAUTO_LOOPBACK_PREVIEW");
            if (!String.IsNullOrEmpty(image)) {
                using (var bitmap = new System.Drawing.Bitmap(form.Width, form.Height)) {
                    form.DrawToBitmap(bitmap, form.ClientRectangle);
                    bitmap.Save(image);
                }
            }
        }
        Console.WriteLine("PASS");
    }

    static void CheckPortRollback() {
        var dir = Path.Combine(Environment.CurrentDirectory, "fixture-state");
        Directory.CreateDirectory(dir);
        var path = Path.Combine(dir, "loopback-bridge.json");
        var bridge = new LoopbackRequest { program = @"D:\Lab\python.exe", kind = "bridge",
            action = "apply", port = 45100, scope = "45100", sid = "synthetic" };
        LoopbackRuntime.SavePort(dir, bridge);
        string previous = bridge.Fingerprint();
        bridge.port++;
        bridge.scope = "45101";
        LoopbackRuntime.SavePort(dir, bridge);
        bridge.action = "remove";
        bridge.name = previous;
        LoopbackRuntime.SavePort(dir, bridge);
        Check(File.ReadAllText(path).Contains(bridge.Fingerprint()), "keep newer preference");
        bridge.name = bridge.Fingerprint();
        LoopbackRuntime.SavePort(dir, bridge);
        Check(!File.Exists(path), "clear only the matching preference");
    }

    static void CheckDocker() {
        string id = new string('b', 64);
        const string project = "sciauto-desktop-test", image = "local/sciauto-workbench:1.0.0";
        string body = new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(new[] {
            new { Id = id, State = "running", Image = image, Labels = new System.Collections.Generic.Dictionary<string,string> {
                {"com.docker.compose.project",project}, {"com.docker.compose.service","sciauto-web"}
            }, Ports = new[] { new { IP = "127.0.0.1", Type = "tcp", PrivatePort = 43216, PublicPort = 43216 } } }
        });
        Func<string,string> match = input => LoopbackDocker.Match(input, project, image, 43216);
        Check(match(body) == id, "workbench mapping");
        foreach (string bad in new[] {"127.0.0.1", "sciauto-web", image, project, "tcp", "running", "43216"})
            Check(match(body.Replace(bad,"0")) == null, "refuse unrelated mapping " + bad);
        Check(match(body.Replace("127.0.0.1","0.0.0.0")) == null, "no wider Docker interface");
        Check(match("["+body.Trim('[',']')+","+body.Trim('[',']')+"]") == null, "ambiguous mapping");
        var entry = LoopbackRepair.Plan(new LoopbackEndpoint { Kind="docker", Program=@"D:\Apps\com.docker.backend.exe",
            Port=43216, Pid=117, Started=3456, ContainerId=id });
        Check(entry != null && entry.scope=="43216" && entry.Preview(false).Contains("Docker"), "Docker preview");
    }
}
