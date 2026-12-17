using System;
using System.IO;
using System.Linq;

internal static partial class Desktop {
    static void RequireTrial(bool value) {
        if (!value) throw new Exception("Trial boundary mismatch");
    }

    public static void CheckTrialPolicy(string python) {
        var check = "--trial-check";
        var choice = "--python=" + python;
        RequireTrial(Trial.Requested(new[] { check, choice }));
        RequireTrial(!Trial.Requested(new[] { "--check", "--mode=local-python" }));
        RequireTrial(Trial.Parse(new[] { choice, check }) == python);
        RequireTrial(Trial.Parse(new[] { "--trial", choice }) == python);
        foreach (var args in new[] {
            new[] { check }, new[] { check, choice, "--configure" }, new[] { check, "--trial" },
            new[] { "--trial", "--python=python.exe" }, new[] { check, "--python=C:python.exe" },
            new[] { check, "--python=\\\\remote\\fake\\python.exe" }, new[] { check, "--python=" + Environment.SystemDirectory },
            new[] { "--trial=wrong", choice }, new[] { "--trial", choice, choice }
        }) {
            RequireTrial(Trial.Requested(args));
            RequireTrial(Trial.Parse(args) == null);
        }
        var key = new String('x',43);
        var local = Trial.ParseSession("http://127.0.0.1:12345/#" + key);
        RequireTrial(local != null);
        foreach (var url in new[] { "https://127.0.0.1:12345", "http://localhost:12345",
            "http://127.1:12345", "http://127.0.0.1:80", "http://127.0.0.1:99999",
            "http://127.0.0.1:12345@localhost", "http://127.0.0.1:12345/a" })
            RequireTrial(Trial.ParseSession(url + "/#" + key) == null);
        RequireTrial(Trial.ParseSession(local.AbsoluteUri + "bad") == null);
        RequireTrial(Trial.ParseSession("http://127.0.0.1:12345/#" + new String('中',43)) == null);
        RequireTrial(Trial.ParseSession(null) == null);
        RequireTrial(Trial.Identity(new String('a',40),40) == new String('a',40));
        RequireTrial(Trial.Identity(new String('f',64),64) == new String('f',64));
        RequireTrial(Trial.Identity(new String('0',40),40) == null);
        RequireTrial(Trial.Identity(new String('z',40),40) == null);
        RequireTrial(Trial.Identity(new String('b',39),40) == null);
        RequireTrial(Trial.Identity(null,64) == null);
        RequireTrial(Trial.SameOrigin(local, "http://127.0.0.1:12345/local/projects"));
        foreach (var url in new[] { "file:///C:/", "http://127.0.0.1:1234", "http://localhost:12345",
            "http://user@127.0.0.1:12345", "mailto:name@example.com", "https://example.com/" })
            RequireTrial(!Trial.SameOrigin(local, url));
        string home = Environment.CurrentDirectory;
        string session = Path.Combine(home,"SCIAuto-trial-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(session);
        string guard = Path.Combine(session,".owner");
        File.WriteAllText(guard,"owned");
        RequireTrial(Trial.OwnsSession(home,session,"owned"));
        RequireTrial(!Trial.OwnsSession(home,session,"wrong"));
        RequireTrial(!Trial.OwnsSession(session,home,"owned"));
        RequireTrial(!Trial.OwnsSession(home,Path.Combine(home,"formal"),"owned"));
        RequireTrial(!Trial.OwnsSession(Path.GetDirectoryName(home),session,"owned"));
        File.Delete(guard);
        RequireTrial(!Trial.OwnsSession(home,session,"owned"));
        Console.WriteLine("PASS isolated trial arguments and origin");
    }
}

internal static class TrialPolicyTest {
    [STAThread]
    public static void Main(string[] args) {
        Desktop.CheckTrialPolicy(args.Single());
    }
}
