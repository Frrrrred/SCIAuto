using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

// A failed initial pairing may already have stopped its server. Use a short-lived,
// unprivileged test listener only after consent and only with the pinned runtime.
internal sealed class LoopbackRuntime : IDisposable {
    readonly Process child;
    internal readonly LoopbackEndpoint Endpoint;

    static string HostChoice(string state, string selected) {
        if (!String.IsNullOrWhiteSpace(selected)) return selected;
        var profile = Path.Combine(state, "setup-profile.json");
        if (!File.Exists(profile)) return Environment.GetEnvironmentVariable("SCIAUTO_PYTHON");
        if (!LoopbackProbe.SafeFile(profile) || new FileInfo(profile).Length > 65536) throw new InvalidDataException();
        var settings = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(profile));
        object choice;
        if (settings.ContainsKey("mode") && Convert.ToString(settings["mode"]) == "local-python") throw new InvalidDataException();
        return settings.TryGetValue("hostPython", out choice) && !String.IsNullOrWhiteSpace(choice as string)
            ? choice as string : Environment.GetEnvironmentVariable("SCIAUTO_PYTHON");
    }

    internal static string Find(string state, string selected) {
        if (String.IsNullOrEmpty(state)) return null;
        var choice = HostChoice(state, selected);
        Dictionary<string, object> pin;
        using (var stream = typeof(LoopbackRuntime).Assembly.GetManifestResourceStream("SCIAuto.Python"))
        using (var reader = new StreamReader(stream))
            pin = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(reader.ReadToEnd());
        foreach (var suffix in new[] { "", "-repair" }) {
            var folder = Path.Combine(state, "runtimes", "python-" + pin["version"] + suffix);
            var python = Path.Combine(folder, "python.exe");
            if (!String.IsNullOrEmpty(choice) && !String.Equals(choice, python, StringComparison.OrdinalIgnoreCase)) continue;
            if (Verified(folder, (Dictionary<string, object>)pin["diagnosticFiles"])) return python;
        }
        return null;
    }

    static bool Verified(string folder, Dictionary<string, object> hashes) {
        using (var sha = SHA256.Create()) {
            foreach (var pair in hashes) {
                var path = Path.Combine(folder, pair.Key);
                if (!LoopbackProbe.SafeFile(path)) return false;
                using (var stream = File.OpenRead(path)) {
                    var digest = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "");
                    if (!String.Equals(digest, pair.Value as string, StringComparison.OrdinalIgnoreCase)) return false;
                }
            }
            return true;
        }
    }

    internal LoopbackRuntime(string state, string program) {
        if (String.IsNullOrEmpty(program) || Find(state, program) != program) throw new InvalidOperationException();
        var code = "import socket,sys;s=socket.socket();s.bind(('127.0.0.1',0));s.listen(32);" +
                   "print(s.getsockname()[1],flush=True);sys.stdin.readline()";
        var start = new ProcessStartInfo(program, "-I -S -B -c \"" + code + "\"") {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true,
            RedirectStandardError = true, CreateNoWindow = true, WorkingDirectory = Path.GetDirectoryName(program)
        };
        child = Process.Start(start);
        try {
            child.BeginErrorReadLine();
            var response = child.StandardOutput.ReadLineAsync();
            if (!response.Wait(6000)) throw new TimeoutException();
            int port;
            if (!Int32.TryParse(response.Result, out port) || port < 1024 || port > 65535) throw new InvalidDataException();
            Endpoint = new LoopbackEndpoint { Kind = "bridge", Pid = child.Id, Port = port, Program = program,
                Started = child.StartTime.ToFileTimeUtc() };
            if (!LoopbackProbe.StillOwns(Endpoint)) throw new InvalidOperationException();
        } catch { Dispose(); throw; }
    }

    public void Dispose() {
        try { child.StandardInput.Close(); child.WaitForExit(1500); }
        catch (IOException) { }
        finally { child.Dispose(); }
    }

    // Never write user files as administrator. Older rollback records must not
    // unpin a newer port. No credentials or other setup fields are persisted.
    internal static void SavePort(string state, LoopbackRequest request) {
        using (var gate = new Mutex(false, @"Local\SCIAuto.BridgePort.v1")) {
            try { if (!gate.WaitOne(1500)) throw new IOException(); }
            catch (AbandonedMutexException) { }
            try { UpdatePort(state, request); }
            finally { gate.ReleaseMutex(); }
        }
    }

    static void UpdatePort(string state, LoopbackRequest request) {
        var path = Path.Combine(state, "loopback-bridge.json");
        var json = new JavaScriptSerializer();
        var exists = File.Exists(path);
        if (exists && !LoopbackProbe.SafeFile(path)) throw new IOException();
        if (request.action == "remove") {
            if (!exists) return;
            if (new FileInfo(path).Length > 4096) throw new IOException();
            var previous = json.Deserialize<Dictionary<string, object>>(File.ReadAllText(path));
            object rule;
            if (previous.TryGetValue("rule", out rule) && request.name == rule as string) File.Delete(path);
            return;
        }
        var data = json.Serialize(new { program = request.program, port = request.port, rule = request.Fingerprint() });
        var tmp = path + "." + Guid.NewGuid().ToString("N");
        using (var stream = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write))
        using (var writer = new StreamWriter(stream, new UTF8Encoding(false))) writer.Write(data);
        try {
            if (exists) File.Replace(tmp, path, null);
            else File.Move(tmp, path);
        } finally { if (File.Exists(tmp)) File.Delete(tmp); }
    }
}
