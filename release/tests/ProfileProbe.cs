using System;
using System.Collections.Generic;
using System.IO;

internal static partial class Desktop {
    static void ProbePendingRestart(string path, string compose, string pair, List<string> roles) {
        int launches = 0, healthChecks = 0;
        var oldHealthy = new Uri("http://127.0.0.1:56543/#old");
        Func<Uri> healthy = () => { healthChecks++; return oldHealthy; };
        Action up = () => { if (++launches == 1) throw new IOException("fixture failure"); };
        try {
            ApplyPendingCompose(path, ReadDockerProfile(path), healthy, up);
            throw new Exception("Reused a healthy container with stale mounts");
        } catch (IOException e) { if (e.Message != "fixture failure") throw; }
        var retry = ReadDockerProfile(path);
        if (!retry.ContainsKey("pendingCompose") || !Equals(retry["pendingCompose"], true))
            throw new Exception("Lost apply request on failure");
        if (RefreshDockerCompose(compose, retry, roles, "2", null, pair, false))
            throw new Exception("Unexpected second compose rewrite");
        if (ApplyPendingCompose(path, retry, healthy, up) != null || launches != 2 || healthChecks != 0)
            throw new Exception("Did not retry up before probing healthy old containers");
        var applied = ReadDockerProfile(path);
        if (applied.ContainsKey("pendingCompose") ||
            ApplyPendingCompose(path, applied, healthy, up) != oldHealthy || launches != 2 || healthChecks != 1)
            throw new Exception("Could not reuse healthy service after successful up");
    }

    static void ProbeWithdrawal(string folder) {
        stateDir = Directory.CreateDirectory(Path.Combine(folder,"withdrawal")).FullName;
        try {
            string request=Path.Combine(stateDir,"reinstall-python.json");
            string profile=Path.Combine(stateDir,"setup-profile.json");
            File.WriteAllText(profile,"{\"mode\":\"local-python\"}");
            string saved=Digest(profile);
            File.WriteAllText(request,"{\"schemaVersion\":1,\"profileSHA256\":\""+saved+"\"}\n");
            string receipt=PendingReinstall();
            if (receipt==null) throw new Exception("missing withdrawal");
            File.AppendAllText(profile," ");
            try { WithdrawReinstall(receipt); throw new Exception("stale approval"); }
            catch (IOException) { }
            if (!File.Exists(request)) throw new Exception("lost request");
            File.WriteAllText(profile,"{\"mode\":\"local-python\"}");
            string original=Digest(request);
            WithdrawReinstall(PendingReinstall());
            var retained=Directory.GetFiles(stateDir,"reinstall-python.withdrawn-*.json");
            if (File.Exists(request) || Digest(profile)!=saved || retained.Length!=1 || Digest(retained[0])!=original)
                throw new Exception("unexpected withdrawal result");
            CheckPendingPythonReinstall();
        } finally { stateDir=folder; }
    }

    internal static void ProbeDeferredDocker(string folder) {
        stateDir = root = folder;
        File.WriteAllText(Path.Combine(folder,"ready"),"probe");
        ConfigureLocalDocker(new List<string>{"workbench"}, "official", 56543,
            Path.Combine(folder, "projects"), false, null);
        string path = Path.Combine(folder, "setup-profile.json");
        string request = Path.Combine(folder, "reinstall-python.json");
        string beforeReinstall = Digest(path);
        File.WriteAllText(request, "{}");
        try {
            ConfigureLocalDocker(new List<string>{"workbench"}, "official", 56543,
                Path.Combine(folder, "projects"), false, null);
            throw new Exception("pending Python request overwritten");
        } catch (IOException ex) {
            if (!ex.Message.Contains("reinstall-python.json") || beforeReinstall!=Digest(path)) throw;
        }
        if (PendingReinstall() != null) throw new Exception("unexpected withdrawal of an invalid request");
        File.Delete(request);
        ProbeWithdrawal(folder);
        string compose = Path.Combine(folder, "compose.active.json");
        using (AcquireLocalServiceLock()) {
            var settings = ReadDockerProfile(path);
            if (Convert.ToBoolean(settings["imagesBuilt"])) throw new Exception("Expected deferred build");
            var all = BuildLocalComposeObject(new List<string>(CanonicalRoles), "2", 56543);
            WriteJson(Path.Combine(folder,"from-windows.json"),all);
            if (!ComposeMatches(Path.Combine(folder,"from-python.json"),all,settings))
                throw new Exception("Windows did not recognize equivalent Python Compose");
            var roles = new List<string>{"workbench"};
            Environment.SetEnvironmentVariable("SCIAUTO_WEB_PORT","56666");
            if (LaunchPort(settings) != 56666) throw new Exception("Ignored temporary port");
            ConfigureDockerLocked(roles, "official", LaunchPort(settings),
                Path.Combine(folder, "projects"), false, null, null, settings);
            Environment.SetEnvironmentVariable("SCIAUTO_WEB_PORT",null);
            settings = ReadDockerProfile(path);
            if (LaunchPort(settings) != 56543 || File.ReadAllText(compose).Contains("56666"))
                throw new Exception("Temporary port persisted after rebuild");
            foreach (string marker in new[]{"pair.json","host.pem"}) File.WriteAllText(Path.Combine(folder, marker),"fixture");
            foreach (var other in new[]{
                BuildLocalComposeObject(new List<string>{"workbench","science"}, "2", 56543),
                BuildLocalComposeObject(roles, "2", 56666),
                BuildLocalComposeObject(roles, "2", 56543, null, folder)}) {
                WriteJson(compose, other);
                if (!RefreshDockerCompose(compose, settings, roles, "2", null, null, false) ||
                    RefreshDockerCompose(compose, settings, roles, "2", null, null, false) ||
                    !Equals(ReadDockerProfile(path)["composeSHA256"], Digest(compose)))
                    throw new Exception("Interrupted configuration was not repaired");
            }
            // Simulate a running, applied configuration. Change only the host pairing mount.
            settings["imagesBuilt"] = true;
            settings.Remove("pendingCompose");
            PublishProfile(path,settings);
            settings["hostPairDir"] = folder;
            if (!RefreshDockerCompose(compose, settings, roles, "2", null, folder, true))
                throw new Exception("Pair-only update was skipped");
            ProbePendingRestart(path, compose, folder, roles);
            ProbePendingRestart(Path.Combine(folder,"python-profile.json"), Path.Combine(folder,"from-python.json"),
                                null, new List<string>(CanonicalRoles));
            settings = ReadDockerProfile(path);
            var custom = ReadJson(compose);
            JsonSection(JsonSection(custom,"services"),"sciauto-web")["labels"] = new { lab = "keep" };
            WriteJson(compose,custom);
            string customHash = Digest(compose);
            try {
                RefreshDockerCompose(compose, settings, roles, "2", null, null, false);
                throw new Exception("Hand-edited Compose replaced");
            } catch (IOException) { }
            try {
                ConfigureDockerLocked(roles,"official",56543,Path.Combine(folder,"projects"),false,null);
                throw new Exception("Setup replaced hand-edited Compose");
            } catch (IOException) { }
            if (Digest(compose) != customHash) throw new Exception("Changed custom file");
            WriteJson(compose, BuildLocalComposeObject(roles, "2", 56543));
            string original = File.ReadAllText(compose);
            bool failed = false;
            using (File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read)) {
                try { CommitDockerConfiguration(compose, new { changed = true }, settings); }
                catch (IOException) { failed = true; }
            }
            if (!failed || File.ReadAllText(compose) != original) throw new Exception("Rollback failed");
            string stale = Path.Combine(folder,"stale.json");
            WriteJson(stale, new { mode = "local-python" });
            try { ReadDockerProfile(stale); throw new Exception("Stale selection accepted"); }
            catch (IOException) { }
            if (!VerifyPostBuildProfilePreservationSelfTest()) throw new Exception("Profile reconciliation failed");
            string before = File.ReadAllText(path);
            bool changed;
            var candidate = ReconcileProfileAfterDockerEnsure(path, settings, false, "staged", out changed);
            if (!changed || File.ReadAllText(path) != before) throw new Exception("Profile published before Compose");
            if (Convert.ToString(candidate["localDistDir"]) != "staged") throw new Exception("Lost new renderer");
        }
    }
}

internal static class ProfileProbe {
    static int Main(string[] args) {
        try { Desktop.ProbeDeferredDocker(args[0]); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }
    }
}
