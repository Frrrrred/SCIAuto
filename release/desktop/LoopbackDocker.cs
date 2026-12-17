using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Net;
using System.Web.Script.Serialization;

// The Docker backend also listens for unrelated apps. Attribute a port only if the
// current user's running Compose service, profile, loopback mapping and owner agree.
internal static partial class LoopbackDocker {
    // A listening port can belong to a restarted service. Do not send a token on this probe.
    internal static string ProbeInstance(int port) {
        var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/local/instance");
        request.Proxy = null;
        request.AllowAutoRedirect = request.KeepAlive = false;
        request.Timeout = request.ReadWriteTimeout = 1600;
        using (var response = (HttpWebResponse)request.GetResponse()) {
            if (response.StatusCode != HttpStatusCode.OK || response.ContentLength <= 0 || response.ContentLength > 256 ||
                !String.Equals((response.ContentType ?? "").Split(';')[0].Trim(), "application/json", StringComparison.OrdinalIgnoreCase))
                return null;
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8)) {
                string body = reader.ReadToEnd();
                var match = Regex.Match(body, "\\A\\{\\s*\"instance\"\\s*:\\s*\"([a-f0-9]{64})\"\\s*\\}\\z");
                return match.Success ? match.Groups[1].Value : null;
            }
        }
    }

    internal static bool Ready(int port) {
        try { return ProbeInstance(port) != null; }
        catch (WebException ex) { if (ex.Response != null) ex.Response.Close(); return false; }
        catch (IOException) { return false; }
    }

    internal static string Project() {
        using (var identity = WindowsIdentity.GetCurrent())
        using (var sha = SHA256.Create())
            return "sciauto-desktop-" + BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(identity.User.Value)), 0, 6)
                .Replace("-", "").ToLowerInvariant();
    }

    sealed class Binding {
        public string IP {get;set;}
        public string Type {get;set;}
        public int PrivatePort {get;set;}
        public int PublicPort {get;set;}
    }
    sealed class Running {
        public string State {get;set;}
        public string Status {get;set;}
        public string ImageID {get;set;}
        public string Id {get;set;}
        public string Image {get;set;}
        public Dictionary<string,string> Labels {get;set;}
        public Binding[] Ports {get;set;}
    }

    internal static string Match(string body, string project, string image, int port) {
        var rows = new JavaScriptSerializer { MaxJsonLength = 131072 }.Deserialize<Running[]>(body);
        if (rows == null || rows.Length != 1) return null;
        var row = rows[0];
        string name, service;
        if (row == null || row.State != "running" || row.Image != image || row.Labels == null ||
            !Regex.IsMatch(row.Id ?? "", @"\A[a-f0-9]{64}\z") ||
            !row.Labels.TryGetValue("com.docker.compose.project", out name) || name != project ||
            !row.Labels.TryGetValue("com.docker.compose.service", out service) || service != "sciauto-web" ||
            row.Ports == null || row.Ports.Count(p => p.PublicPort == port) != 1 ||
            !row.Ports.Any(p => p.IP == "127.0.0.1" && p.Type == "tcp" && p.PublicPort == port && p.PrivatePort == port))
            return null;
        return row.Id;
    }

    static string ReadMapping(string filters) {
        try { return QueryLocal("dockerDesktopLinuxEngine", filters); }
        catch (TimeoutException) { return QueryLocal("docker_engine", filters); }
    }

    static string QueryLocal(string pipeName, string filters) {
        // One read-only query, no Docker CLI, user-provided command, remote daemon or inspection of container env.
        using (var pipe = new NamedPipeClientStream(".", pipeName, PipeDirection.InOut,
                PipeOptions.Asynchronous, TokenImpersonationLevel.Identification)) {
            pipe.Connect(250);
            byte[] request = Encoding.ASCII.GetBytes("GET /containers/json?filters=" + Uri.EscapeDataString(filters) +
                " HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n");
            pipe.Write(request, 0, request.Length);
            var buffer = new byte[131072];
            int total = 0;
            var timer = System.Diagnostics.Stopwatch.StartNew();
            while (total < buffer.Length) {
                var read = pipe.ReadAsync(buffer, total, buffer.Length - total);
                int remaining = 1250 - (int)timer.ElapsedMilliseconds;
                if (remaining < 1 || !read.Wait(remaining)) throw new TimeoutException();
                if (read.Result == 0) break;
                total += read.Result;
            }
            var response = Encoding.UTF8.GetString(buffer, 0, total);
            int start = response.IndexOf("\r\n\r\n", StringComparison.Ordinal);
            if (start < 0 || total == buffer.Length || !Regex.IsMatch(response, @"\AHTTP/1\.[01] 200 ")) return null;
            return response.Substring(start + 4);
        }
    }

    internal static LoopbackEndpoint Detect(string state, Dictionary<int,int> owners) {
        if (String.IsNullOrEmpty(state)) return null;
        try {
            var file = Path.Combine(state, "setup-profile.json");
            if (!LoopbackProbe.SafeFile(file) || new FileInfo(file).Length > 65536) return null;
            var profile = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(file));
            object mode, number, tags, tag;
            if (!profile.TryGetValue("mode", out mode) || (mode as string) != "local-docker" ||
                !profile.TryGetValue("port", out number) || !(number is int) ||
                !profile.TryGetValue("imageTags", out tags) || !(tags is Dictionary<string,object>) ||
                !((Dictionary<string,object>)tags).TryGetValue("workbench", out tag) || !(tag is string)) return null;
            int port = (int)number, pid;
            var configured = Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT");
            if (!String.IsNullOrEmpty(configured) && !Int32.TryParse(configured, out port)) return null;
            if (port < 1024 || port > 65535 || !owners.TryGetValue(port, out pid) || pid <= 0) return null;
            var owner = LoopbackProbe.Identity(pid);
            if (owner == null || !String.Equals(Path.GetFileName(owner.Program), "com.docker.backend.exe",
                                                StringComparison.OrdinalIgnoreCase)) return null;
            string project = Project();
            string body = ReadMapping("{\"label\":[\"com.docker.compose.project=" + project + "\",\"com.docker.compose.service=sciauto-web\"]}");
            string container = body == null ? null : Match(body, project, (string)tag, port);
            if (container == null) return null;
            owner.Kind = "docker";
            owner.StateDir = state;
            owner.Port = port;
            owner.ContainerId = container;
            return owner;
        } catch (Exception) { return null; } // No verified mapping, no Docker rule.
    }
}
