// Shared by the desktop and installer. Only read projected metadata, never
// container environments, command lines, health logs or volume contents.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

internal sealed class DockerInventory {
    const string Init = "sciauto-ipc-init";
    const string Web = "sciauto-web";
    const string Pair = "/run/sciauto-host-pair";
    const string Ipc = "/run/sciauto-ipc";
    static readonly Dictionary<string,string> Services = new Dictionary<string,string> {
        { "workbench", Web }, { "paper", "sciauto-paper-mcp" },
        { "science", "sciauto-science-runner" }, { "typesetter", "sciauto-typesetter" }
    };
    const string VolumeFormat = "{{.Name}}|{{.Driver}}|{{.Scope}}|{{.CreatedAt}}|" +
        "{{index .Labels \"com.docker.compose.project\"}}|{{index .Labels \"com.docker.compose.volume\"}}|" +
        "{{if .Options}}custom{{else if .Labels}}plain{{else}}unlabelled{{end}}";
    const string ContainerFormat = "{\"Id\":{{json .Id}},\"Image\":{{json .Image}},\"Tag\":{{json .Config.Image}}," +
        "\"Project\":{{json (index .Config.Labels \"com.docker.compose.project\")}}," +
        "\"Service\":{{json (index .Config.Labels \"com.docker.compose.service\")}}," +
        "\"Oneoff\":{{json (index .Config.Labels \"com.docker.compose.oneoff\")}}," +
        "\"Status\":{{json .State.Status}},\"ExitCode\":{{.State.ExitCode}},\"Pid\":{{.State.Pid}}," +
        "\"Health\":{{with index .State \"Health\"}}{{json .Status}}{{else}}\"\"{{end}}," +
        "\"Tmpfs\":{{json (index .HostConfig \"Tmpfs\")}}," +
        "\"Mounts\":{{json .Mounts}},\"Ports\":{{json (index .NetworkSettings \"Ports\")}}}";

    sealed class Container {
        public string Id { get; set; }
        public string Project { get; set; }
        public string Service { get; set; }
        public string Oneoff { get; set; }
        public string Tag { get; set; }
        public string Image { get; set; }
        public string Status { get; set; }
        public int? ExitCode { get; set; }
        public int? Pid { get; set; }
        public string Health { get; set; }
        public Dictionary<string,string> Tmpfs { get; set; }
        public Mount[] Mounts { get; set; }
        public Dictionary<string,Endpoint[]> Ports { get; set; }
    }
    sealed class Mount {
        public string Type { get; set; }
        public string Name { get; set; }
        public string Source { get; set; }
        public string Destination { get; set; }
        public bool? RW { get; set; }
    }
    sealed class Endpoint {
        public string HostIp { get; set; }
        public string HostPort { get; set; }
    }

    readonly Func<string[],string> run;
    readonly string project, port, hostPair;
    readonly Dictionary<string,string> tags = new Dictionary<string,string>();
    readonly Dictionary<string,string> volumes = new Dictionary<string,string>();

    internal DockerInventory(Func<string[],string> run, string project, Dictionary<string,string> images,
                             Dictionary<string,string> bindings, int port, string hostPair = null) {
        Require(Regex.IsMatch(project ?? "", @"\A[a-z0-9][a-z0-9_-]*\z") && port > 0 && port <= 65535, "实例名称或端口");
        this.run = run;
        this.project = project;
        this.port = port.ToString(CultureInfo.InvariantCulture);
        this.hostPair = String.IsNullOrEmpty(hostPair) ? null : hostPair.Replace('\\','/').TrimEnd('/');
        Require(this.hostPair == null || Regex.IsMatch(this.hostPair, @"\A[A-Za-z]:/"), "配对目录");
        foreach (var entry in images) {
            Require(Services.ContainsKey(entry.Key) &&
                Regex.IsMatch(entry.Value ?? "", @"\A[a-z0-9][a-z0-9./_-]*:[\w.-]+\z"), "镜像角色或标签");
            tags.Add(Services[entry.Key], entry.Value);
        }
        Require(tags.ContainsKey(Web) && tags.Values.Distinct().Count() == tags.Count, "工作台镜像或角色标签");
        SetVolumes(bindings, images.ContainsKey("science"));
    }

    static void Require(bool ok, string field) {
        if (!ok) throw new IOException("Docker " + field + "与当前实例不符或尚未就绪。请检查 Docker Desktop 后重试。");
    }

    void SetVolumes(Dictionary<string,string> bindings, bool science) {
        string group = null;
        Require(bindings.Count == 0 || bindings.Count == 4, "恢复卷数目");
        foreach (string role in new[] { "projects", "vault", "credentials", "ipc" }) {
            string name = project + "_sciauto_" + role;
            if (bindings.Count != 0) {
                Require(bindings.TryGetValue("SCIAUTO_" + role.ToUpperInvariant() + "_VOLUME", out name), "恢复卷映射");
                var match = Regex.Match(name ?? "", @"\A" + Regex.Escape(project) + @"_restore_([a-f0-9]{32})_" + role + @"\z");
                Require(match.Success && (group == null || group == match.Groups[1].Value), "恢复卷分组");
                group = match.Groups[1].Value;
            }
            volumes.Add(role, name);
        }
        if (science) volumes.Add("packages", project + "_sciauto_packages");
    }

    static string[] Rows(string text) {
        return (text ?? "").Split(new[] { '\r','\n' }, StringSplitOptions.RemoveEmptyEntries);
    }

    string[] Read(string kind, string format, IEnumerable<string> names) {
        return Rows(run(new[] { kind, "inspect", "--format", format }.Concat(names).ToArray()));
    }

    static bool Created(string value) {
        DateTimeOffset created;
        return Regex.IsMatch(value, @"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})\z") &&
            DateTimeOffset.TryParse(value, CultureInfo.InvariantCulture, DateTimeStyles.None, out created);
    }

    internal string VolumeIdentity() {
        var expected = volumes.ToDictionary(x => x.Value, x => "sciauto_" + x.Key);
        var rows = Read("volume", VolumeFormat, expected.Keys);
        int legacy = 0;
        foreach (string row in rows) {
            string[] v = row.Split('|');
            Require(v.Length == 7 && expected.ContainsKey(v[0]) && v[1] == "local" && v[2] == "local" &&
                Created(v[3]), "数据卷归属或创建记录");
            // Pre-Compose installations created all four core volumes together
            // without labels. Never adopt a mixed group, restore alias or custom
            // driver. Inspect also requires the exact mounts on the live services.
            if (v[6]=="unlabelled") {
                Require(v[4]=="" && v[5]=="" && expected[v[0]]!="sciauto_packages" &&
                    v[0]==project+"_"+expected[v[0]], "旧版数据卷");
                legacy++;
            } else Require(v[4]==project && v[5]==expected[v[0]] && v[6]=="plain", "数据卷归属");
            expected.Remove(v[0]);
        }
        Require(expected.Count == 0 && (legacy==0 || legacy==4), "数据卷清单");
        return String.Join("\n", rows.OrderBy(row => row, StringComparer.Ordinal));
    }

    Dictionary<string,string> ImageIds() {
        string[] names = tags.Values.ToArray();
        string[] ids = Read("image", "{{.Id}}", names);
        Require(ids.Length == names.Length && ids.All(id => Regex.IsMatch(id, @"\Asha256:[0-9a-f]{64}\z")), "镜像清单");
        return names.Zip(ids, (name,id) => new { name,id }).ToDictionary(x => x.name, x => x.id);
    }

    string[] Members() {
        var ids = Rows(run(new[] { "ps", "--all", "--no-trunc", "--filter",
            "label=com.docker.compose.project=" + project, "--format", "{{.ID}}" }));
        Require(ids.Length == tags.Count + 1 && ids.Distinct().Count() == ids.Length &&
            ids.All(id => Regex.IsMatch(id, @"\A[0-9a-f]{64}\z")), "项目容器清单");
        return ids;
    }

    static Container ParseContainer(JavaScriptSerializer json, string row) {
        try { return json.Deserialize<Container>(row); }
        catch (ArgumentException e) { throw new IOException("无法读取 Docker 容器记录。", e); }
        catch (InvalidOperationException e) { throw new IOException("无法识别 Docker 容器记录。", e); }
    }

    void VerifyState(Container c, bool idle) {
        if (c.Service == Init) {
            Require(c.Status == "exited" && c.ExitCode == 0 && c.Pid == 0, "配对卷初始化状态");
            return;
        }
        Require(c.Status == "running" && c.Pid > 0 &&
            (c.Health == "healthy" || (!idle && c.Service == Web && c.Health == "starting")), "服务健康状态");
        if (idle) VerifyIdle(c);
    }

    internal string Inspect(bool idle) {
        var ids = Members();
        var pending = new HashSet<string>(ids);
        var services = new Dictionary<string,string>(tags) { { Init, tags[Web] } };
        var images = ImageIds();
        VolumeIdentity();
        var json = new JavaScriptSerializer();
        string web = null;
        foreach (string row in Read("container", ContainerFormat, ids)) {
            var c = ParseContainer(json, row);
            Require(c != null && pending.Remove(c.Id) && c.Project == project &&
                String.Equals(c.Oneoff, "False", StringComparison.OrdinalIgnoreCase) &&
                c.Service != null && services.ContainsKey(c.Service), "容器归属或角色");
            Require(c.Tag == services[c.Service] && c.Image == images[c.Tag], "实际运行镜像");
            services.Remove(c.Service);
            VerifyPorts(c);
            VerifyMounts(c);
            VerifyState(c, idle);
            if (c.Service == Web) web = c.Id;
        }
        Require(pending.Count == 0 && services.Count == 0 && web != null, "容器检查结果");
        Require(new HashSet<string>(ids).SetEquals(Members()), "检查期间的容器清单");
        return web;
    }

    void VerifyPorts(Container c) {
        bool found = false;
        if (c.Ports != null) foreach (var pair in c.Ports) {
            if (pair.Value == null || pair.Value.Length == 0) continue; // EXPOSE without publication
            Require(c.Service == Web && pair.Key == port + "/tcp" && pair.Value.Length == 1 &&
                pair.Value[0] != null && pair.Value[0].HostIp == "127.0.0.1" && pair.Value[0].HostPort == port, "端口映射");
            found = true;
        }
        Require(found == (c.Service == Web), "工作台端口");
    }

    bool ExpectedPair(string source) {
        if (hostPair == null || String.IsNullOrEmpty(source)) return false;
        string linux = Char.ToLowerInvariant(hostPair[0]) + hostPair.Substring(2);
        string path = source.Replace('\\','/');
        return new[] { hostPair, "/run/desktop/mnt/host/" + linux, "/host_mnt/" + linux }
            .Contains(path, StringComparer.OrdinalIgnoreCase);
    }

    Dictionary<string,string> RequiredMounts(string service) {
        var expected = new Dictionary<string,string> { { Ipc, volumes["ipc"] } };
        if (service == Web) {
            expected.Add("/data/projects", volumes["projects"]);
            expected.Add("/home/sciauto/.sciauto_blind_vault", volumes["vault"]);
            expected.Add("/home/sciauto/.config/sciauto/credentials", volumes["credentials"]);
        }
        if (service == Services["science"] || service == Services["typesetter"])
            expected.Add("/workspace", volumes["projects"]);
        if (service == Services["science"]) expected.Add("/var/lib/sciauto-packages", volumes["packages"]);
        return expected;
    }

    void VerifyMounts(Container c) {
        var expected = RequiredMounts(c.Service);
        bool web = c.Service == Web, init = c.Service == Init;
        bool pair = web && hostPair != null, tmp = !web && !init;
        // Compose tmpfs entries can be recorded outside Mounts.
        Require(c.Tmpfs == null || c.Tmpfs.Keys.All(path => tmp && path == "/tmp"), "临时目录挂载");
        Require(c.Mounts != null, "挂载清单");
        foreach (var m in c.Mounts) {
            Require(m != null && m.Destination != null, "挂载记录");
            if (pair && m.Type == "bind" && m.Destination == Pair && m.RW == false && ExpectedPair(m.Source)) {
                pair = false;
            } else if (tmp && m.Type == "tmpfs" && m.Destination == "/tmp" && m.RW == true) {
                tmp = false;
            } else {
                Require(m.Type == "volume" && expected.ContainsKey(m.Destination) && expected[m.Destination] == m.Name &&
                    m.RW == (m.Destination != Ipc || web || init), "卷挂载或读写模式");
                expected.Remove(m.Destination);
            }
        }
        Require(expected.Count == 0 && !pair, "必要挂载");
    }

    void VerifyIdle(Container c) {
        string[] rows = Rows(run(new[] { "top", c.Id, "-eo", "pid,ppid,comm" }));
        // Docker's short-lived HTTP health probe may be visible to top.
        // Require a fresh, strictly idle sample instead of exempting any process.
        if (rows.Length>2) {
            System.Threading.Thread.Sleep(400);
            rows = Rows(run(new[] { "top", c.Id, "-eo", "pid,ppid,comm" }));
        }
        if (rows.Length != 2 || !Regex.IsMatch(rows[0], @"^\s*PID\s+PPID\s+COMMAND\s*$"))
            throw new IOException("Docker 服务中可能仍有活动进程。请等任务完成并关闭终端后重试。");
        string[] fields = Regex.Split(rows[1].Trim(), @"\s+");
        Require(fields.Length == 3 && fields[0] == c.Pid.Value.ToString(CultureInfo.InvariantCulture) &&
            Regex.IsMatch(fields[1], @"^[0-9]+$") && fields[2] == (c.Service == Web ? "sciauto-workben" : "python3"),
            "服务主进程");
    }
}
