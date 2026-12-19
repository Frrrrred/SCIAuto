using System;
using System.IO;
using System.Linq;
using System.Windows.Forms;

internal static class RecoveryTest {
    [STAThread] static int Main(string[] args) {
        try {
            Desktop.VerifyRecovery(args[0]);
            Console.WriteLine("PASS");
            return 0;
        } catch (Exception e) {
            Console.Error.WriteLine(e.Message);
            return 1;
        }
    }
}

internal static partial class Desktop {
    static void CheckRecovery(bool ok, string reason) {
        if (!ok) throw new InvalidOperationException(reason);
    }

    internal static void VerifyRecovery(string py) {
        root = Environment.CurrentDirectory;
        stateDir = Path.Combine(root, "state");
        string profile = Path.Combine(stateDir, "setup-profile.json");
        string projects = Path.Combine(root, "原有 项目");
        WriteJson(profile, new { mode="local-python", basePython=py, projectsDir=projects, port=57891 });
        string before = File.ReadAllText(profile);
        string scenario = Path.Combine(stateDir, "case");
        File.WriteAllText(scenario, "quiet");
        try {
            ConfigureLocalPython(py, 0, null, null);
            throw new Exception("quiet setup silently recovered");
        } catch (IOException err) {
            CheckRecovery(err.Message.Contains("依赖冲突") && err.Message.Contains("配置向导") &&
                          !err.Message.Contains("recoveryId") &&
                          !err.Message.Contains(new string('a',64)), "quiet output must hide the recovery ID");
        }
        int prompts = 0;
        Func<string, bool> approve = message => {
            prompts++;
            CheckRecovery(message.Contains("依赖冲突") && !message.Contains(new string('a',64)), "unsafe prompt");
            return File.ReadAllText(scenario) != "cancel";
        };
        File.WriteAllText(scenario, "cancel");
        CheckRecovery(!ConfigureLocalPython(py, 0, null, null, approve) && prompts == 1, "cancellation");
        File.WriteAllText(scenario, "allow");
        string success = null;
        CheckRecovery(ConfigureLocalPython(py, 57892, Path.Combine(root, "new-project"), null, approve,
                                         message => success = message) && prompts == 2, "confirmed retry");
        CheckRecovery(success != null && success.Contains(projects) && success.Contains("57891") &&
                      !success.Contains("57892"), "wrong post-recovery values");
        foreach (var test in new[] {"conflict-again", "incomplete", "bad-id", "other", "extra", "trace", "noise",
                                     "control", "duplicate", "wrong-code", "warning"}) {
            File.WriteAllText(scenario, test);
            try {
                ConfigureLocalPython(py, 0, null, null, approve);
                throw new Exception("unexpected success " + test);
            } catch (IOException err) {
                CheckRecovery(prompts == (test == "conflict-again" ? 3 : 4) && !err.Message.Contains("recoveryId") &&
                              !err.Message.Contains(new string('a',64)), "unexpected prompt or receipt " + test);
                if (test == "trace")
                    CheckRecovery(!err.Message.Contains("private.py") && !err.Message.Contains("Traceback") &&
                                  err.Message.Contains("请检查安装目录"), "trace leaked or missing context");
            }
        }
        CheckRecovery(File.ReadAllText(profile) == before, "profile changed");
        File.WriteAllText(scenario, "trace");
        try {
            EnsureBackendReady();
            throw new Exception("unexpected startup");
        } catch (IOException err) {
            CheckRecovery(err.Message.Contains("请检查安装目录") && !err.Message.Contains("private.py") &&
                          !err.Message.Contains("Traceback"), "invalid startup guidance");
        }
        using (var win = new StudioDesktopWindow(null, true, true) { Opacity=0, ShowInTaskbar=false }) {
            int starts = 0, opens = 0;
            win.ConfigureEnvironment = target => {
                CheckRecovery(target == null, "wrong wizard");
                return ++opens == 1 ? SetupResult.Cancelled : SetupResult.Configured;
            };
            win.ShowStartupError("failed", () => starts++);
            var button = win.Controls.Find("startupConfigure", true).Single() as Button;
            CheckRecovery(button.Visible && button.Enabled, "missing setup action");
            button.PerformClick();
            CheckRecovery(opens == 1 && starts == 0, "restarted after cancellation");
            button.PerformClick();
            CheckRecovery(opens == 2 && starts == 1, "did not retry after confirmation");
            win.ShowStartupError("missing WebView2", null, true);
            CheckRecovery(!button.Visible, "offered unrelated recovery");
        }
    }
}
