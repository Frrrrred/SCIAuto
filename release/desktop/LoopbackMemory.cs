using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

internal static partial class LoopbackDocker {
    // Keep the public IDs aligned with the downloader. A private migration may
    // pin one locally rebuilt image; a tag or a listener alone never suffices.
    static bool MemoryImage(Running row, string localId) {
        string title, source, digest;
        if (row.Labels == null ||
            !row.Labels.TryGetValue("org.opencontainers.image.title", out title) || title != "SCIAutoMemory" ||
            !row.Labels.TryGetValue("org.opencontainers.image.source", out source) ||
            source != "https://github.com/Frrrrred/SCIAuto" ||
            !Regex.IsMatch(row.ImageID ?? "", @"\Asha256:[a-f0-9]{64}\z")) return false;
        if (row.ImageID == localId ||
            row.ImageID == "sha256:c78a03a77e5a0697e840a99c8940948357b4c909a09b5094ef05534cf06cefa6" ||
            row.ImageID == "sha256:404327a045632e53d38ee415f08f75ba6224c26f77032f6cebee6e346ac33430") return true;
        if (row.Image != "local/sciautomemory:1.1.0-source" ||
            !row.Labels.TryGetValue("io.sciauto.role-input", out digest)) return false;
        using (var recipe = typeof(LoopbackDocker).Assembly.GetManifestResourceStream("SCIAuto.MemoryRecipe")) {
            if (recipe == null) return false;
            using (var reader = new StreamReader(recipe,Encoding.UTF8))
                return digest == MemoryRecipeHash(reader.ReadToEnd());
        }
    }

    // build_slim_runtime reads the recipe as text before hashing the UTF-8 payload.
    internal static string MemoryRecipeHash(string text) {
        byte[] data = Encoding.UTF8.GetBytes(text.Replace("\r\n","\n").Replace('\r','\n'));
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
    }

    static bool ExactMapping(Binding[] ports, int inner, int outer) {
        var matches = ports.Where(p => p.PrivatePort == inner || p.PublicPort == outer).ToArray();
        return matches.Length == 1 && matches[0].IP == "127.0.0.1" && matches[0].Type == "tcp" &&
            matches[0].PrivatePort == inner && matches[0].PublicPort == outer;
    }

    internal static LoopbackEndpoint[] MemoryMappings(string json, int port, string localId) {
        var rows = new JavaScriptSerializer { MaxJsonLength = 131072, RecursionLimit = 16 }.Deserialize<Running[]>(json);
        var none = new LoopbackEndpoint[0];
        if (port < 1024 || port > 65535 || rows == null || rows.Any(r => r == null || r.Ports == null ||
            r.Ports.Any(p => p == null))) return none;
        var targets = rows.Where(r => r.Ports.Any(p => p.PublicPort == port)).ToArray();
        if (targets.Length != 1) return none;
        var row = targets[0];
        if (!MemoryImage(row,localId) || row.State != "running" ||
            !(row.Status ?? "").EndsWith("(healthy)", StringComparison.Ordinal) ||
            !Regex.IsMatch(row.Id ?? "", @"\A[a-f0-9]{64}\z") || !ExactMapping(row.Ports,8888,port)) return none;
        var result = new List<LoopbackEndpoint> {
            new LoopbackEndpoint { Kind="docker", ContainerId=row.Id, MemoryPort=8888, Port=port }
        };
        // The embedded dashboard only supports the default API/console pair.
        if (port == 8888 && rows.Count(r => r.Ports.Any(p => p.PublicPort == 9999)) == 1 &&
            ExactMapping(row.Ports,9999,9999))
            result.Add(new LoopbackEndpoint { Kind="docker", ContainerId=row.Id, MemoryPort=9999, Port=9999 });
        return result.ToArray();
    }

    internal static int MemoryApiPort(string current, string legacy) {
        string raw = current ?? legacy ?? "8888";
        int value;
        return Regex.IsMatch(raw, @"\A[0-9]{1,5}\z") &&
               Int32.TryParse(raw, NumberStyles.None, CultureInfo.InvariantCulture, out value) &&
               value >= 1024 && value <= 65535 ? value : 0;
    }

    internal static List<LoopbackEndpoint> MemoryTargets(string state, Dictionary<int,int> owners) {
        var found = new List<LoopbackEndpoint>();
        try {
            int port = MemoryApiPort(Environment.GetEnvironmentVariable("SCIAUTO_MEMORY_PORT"),
                                     Environment.GetEnvironmentVariable("SCIAUTO_HINDSIGHT_PORT"));
            int pid;
            if (port == 0 || !owners.TryGetValue(port, out pid) || pid <= 0) return found;
            var owner = LoopbackProbe.Identity(pid);
            if (owner == null || !String.Equals(Path.GetFileName(owner.Program), "com.docker.backend.exe",
                                                StringComparison.OrdinalIgnoreCase)) return found;
            string pin = String.IsNullOrEmpty(state) ? null : Path.Combine(state,"sciautomemory-image.id");
            string localId = LoopbackProbe.SafeFile(pin) && new FileInfo(pin).Length <= 80 ? File.ReadAllText(pin).Trim() : null;
            string body = ReadMapping("{\"label\":[\"org.opencontainers.image.title=SCIAutoMemory\"]}");
            if (String.IsNullOrEmpty(body)) return found;
            foreach (var e in MemoryMappings(body, port, localId)) {
                int actual;
                if (!owners.TryGetValue(e.Port,out actual) || actual != pid) continue;
                e.StateDir = state;
                e.Pid = pid;
                e.Program = owner.Program;
                e.Started = owner.Started;
                found.Add(e);
            }
        } catch (Exception) { found.Clear(); }
        return found;
    }

    internal static bool MemoryResponse(int inner, string type, string body) {
        if (inner == 9999) return type == "text/html" &&
            (body.Contains("<title>SCIAutoMemory Control Plane</title>") || body.Contains("<title>SCIAutoMemory</title>"));
        if (inner != 8888 || type != "application/json") return false;
        var result = new JavaScriptSerializer { MaxJsonLength=4096, RecursionLimit=4 }.Deserialize<Dictionary<string,object>>(body);
        object status, database;
        return result != null && result.TryGetValue("status",out status) && (status as string) == "healthy" &&
            result.TryGetValue("database", out database) && (database as string) == "connected";
    }

    internal static bool ServiceReady(LoopbackEndpoint endpoint) {
        if (!endpoint.IsMemory) return Ready(endpoint.Port);
        bool api = endpoint.MemoryPort == 8888;
        var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + endpoint.Port +
                                                       (api ? "/health/ready" : "/dashboard"));
        request.AllowAutoRedirect = request.KeepAlive = false;
        request.Proxy = null;
        request.Timeout = request.ReadWriteTimeout = 1600;
        try {
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var stream = response.GetResponseStream()) {
                if (response.StatusCode != HttpStatusCode.OK) return false;
                var buffer = new byte[api ? 4097 : 131072];
                int total = 0;
                while (total < buffer.Length) {
                    int count = stream.Read(buffer,total,buffer.Length-total);
                    if (count == 0) break;
                    total += count;
                }
                return (!api || total < buffer.Length) && MemoryResponse(endpoint.MemoryPort,
                    (response.ContentType ?? "").Split(';')[0].Trim().ToLowerInvariant(),Encoding.UTF8.GetString(buffer,0,total));
            }
        } catch (WebException exc) { if (exc.Response != null) exc.Response.Close(); return false; }
          catch (IOException) { return false; }
          catch (ArgumentException) { return false; }
          catch (InvalidOperationException) { return false; }
    }
}
