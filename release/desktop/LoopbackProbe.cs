using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;

internal sealed class LoopbackEndpoint {
    internal string Kind, Program;
    internal int Port, Pid;
    internal long Started;
    internal int ParentPid;
    internal string StateDir;
    internal int RecordedBridgePort;
    internal string ContainerId;
    internal int MemoryPort;
    internal bool IsMemory { get { return MemoryPort == 8888 || MemoryPort == 9999; } }
    internal LoopbackEndpoint Launcher;
}

internal static class LoopbackProbe {
    const int IPv4 = 2, OwnerPidListener = 3, InsufficientBuffer = 122;
    // MIB_TCPROW_OWNER_PID consists of six DWORDs, including a network-order port.
    const int RowBytes = 24;

    [DllImport("iphlpapi.dll")]
    static extern int GetExtendedTcpTable(IntPtr table, ref int bytes, bool sort, int family, int type, int reserved);

    internal static Dictionary<int, int> Owners() {
        var owners = new Dictionary<int, int>();
        int bytes = 0;
        int result = GetExtendedTcpTable(IntPtr.Zero, ref bytes, false, IPv4, OwnerPidListener, 0);
        for (int attempt = 0; result == InsufficientBuffer && attempt < 3; attempt++) {
            if (bytes < 4 || bytes > 16 * 1024 * 1024) break;
            int allocated = bytes;
            IntPtr buffer = Marshal.AllocHGlobal(allocated);
            try {
                result = GetExtendedTcpTable(buffer, ref bytes, false, IPv4, OwnerPidListener, 0);
                if (result != 0) continue;
                int count = Marshal.ReadInt32(buffer);
                if (count < 0 || count > (allocated - 4) / RowBytes) break;
                for (int row = 0; row < count; row++) {
                    int offset = 4 + row * RowBytes;
                    if (Marshal.ReadInt32(buffer, offset + 4) != 0x0100007f) continue;
                    int port = (Marshal.ReadByte(buffer, offset + 8) << 8) | Marshal.ReadByte(buffer, offset + 9);
                    int pid = Marshal.ReadInt32(buffer, offset + 20);
                    int other;
                    owners[port] = owners.TryGetValue(port, out other) && other != pid ? 0 : pid;
                }
            } finally { Marshal.FreeHGlobal(buffer); }
        }
        return owners;
    }

    // Check from the root down so a junction cannot redirect a later check to a network share.
    internal static bool SafeFile(string path) {
        if (String.IsNullOrEmpty(path) || path.Length < 4 || path[1] != ':' || path[2] != '\\' ||
            path.IndexOf(':', 2) != -1) return false;
        try {
            if (!String.Equals(path, Path.GetFullPath(path), StringComparison.OrdinalIgnoreCase)) return false;
            string current = Path.GetPathRoot(path);
            if (new DriveInfo(current).DriveType != DriveType.Fixed) return false;
            foreach (string part in path.Substring(current.Length).Split('\\')) {
                current = Path.Combine(current, part);
                if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return false;
            }
            return File.Exists(path);
        } catch (IOException) { return false; }
          catch (UnauthorizedAccessException) { return false; }
          catch (ArgumentException) { return false; }
          catch (NotSupportedException) { return false; }
    }

    static LoopbackEndpoint Record(string dir, string kind, string name) {
        if (String.IsNullOrEmpty(dir)) return null;
        try {
            var file = Path.Combine(dir, name);
            if (!SafeFile(file) || new FileInfo(file).Length > 16384) return null;
            var json = new JavaScriptSerializer { MaxJsonLength = 16384, RecursionLimit = 4 };
            var record = json.Deserialize<Dictionary<string, object>>(File.ReadAllText(file));
            object pid, started, port;
            long time;
            if (record == null || !record.TryGetValue("pid", out pid) || !(pid is int) || (int)pid <= 0 ||
                !record.TryGetValue("started", out started) ||
                !Int64.TryParse(started as string, NumberStyles.None, CultureInfo.InvariantCulture, out time) || time <= 0 ||
                time.ToString(CultureInfo.InvariantCulture) != (string)started)
                return null;
            if (record.TryGetValue("port", out port)) {
                if (!(port is int) || (int)port < 1 || (int)port > 65535) return null;
            } else {
                if (kind != "bridge") return null;
                port = 0; // Legacy bridge records can only identify a unique listener.
            }
            object launcher;
            record.TryGetValue("venvPython", out launcher);
            return new LoopbackEndpoint { Kind = kind, Pid = (int)pid, Started = time, Port = (int)port,
                                          RecordedBridgePort = kind == "bridge" ? (int)port : 0,
                                          Program = launcher as string, StateDir = dir };
        } catch (IOException) { return null; }
          catch (UnauthorizedAccessException) { return null; }
          catch (ArgumentException) { return null; }
          catch (InvalidOperationException) { return null; }
          catch (FormatException) { return null; }
          catch (OverflowException) { return null; }
    }

    static bool IsCC(string file) {
        return String.Equals(file, "cc-switch.exe", StringComparison.OrdinalIgnoreCase) ||
               String.Equals(file, "cc_switch.exe", StringComparison.OrdinalIgnoreCase);
    }

    static bool ValidName(string kind, string path) {
        string file = Path.GetFileName(path);
        if (kind == "cc") return IsCC(file);
        return (kind == "bridge" || kind == "local") && String.Equals(file, "python.exe", StringComparison.OrdinalIgnoreCase);
    }

    [DllImport("kernel32.dll")]
    static extern SafeWaitHandle OpenProcess(int access, bool inherit, int pid);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool QueryFullProcessImageName(SafeWaitHandle process, int flags, StringBuilder path, ref int length);

    [DllImport("kernel32.dll")]
    static extern bool GetProcessTimes(SafeWaitHandle process, out long started, out long exit, out long kernel, out long user);

    [DllImport("kernel32.dll")]
    static extern int WaitForSingleObject(SafeWaitHandle process, int milliseconds);

    [DllImport("ntdll.dll")]
    static extern int NtQueryInformationProcess(SafeWaitHandle process, int kind, [Out] IntPtr[] info,
                                                 int bytes, out int returned);

    static int ParentPid(SafeWaitHandle process) {
        // The sixth pointer-sized field of PROCESS_BASIC_INFORMATION is the creating PID.
        var info = new IntPtr[6];
        int bytes = info.Length * IntPtr.Size, read;
        if (NtQueryInformationProcess(process, 0, info, bytes, out read) != 0 || read != bytes) return 0;
        return unchecked((int)info[5].ToInt64());
    }

    // Same PID pin and native creation FILETIME as local_setup._process_instance. No process memory access.
    internal static LoopbackEndpoint Identity(int pid) {
        const int QueryLimitedInformation = 0x1000, Synchronize = 0x100000, WaitTimeout = 258;
        using (var process = OpenProcess(QueryLimitedInformation | Synchronize, false, pid)) {
            long started, exit, kernel, user;
            if (process.IsInvalid || !GetProcessTimes(process, out started, out exit, out kernel, out user)) return null;
            int length = 32768;
            var name = new StringBuilder(length);
            if (!QueryFullProcessImageName(process, 0, name, ref length)) return null;
            var path = name.ToString();
            if (!SafeFile(path) || WaitForSingleObject(process, 0) != WaitTimeout) return null;
            return new LoopbackEndpoint { Pid = pid, Started = started, Program = path, ParentPid = ParentPid(process) };
        }
    }

    internal static List<LoopbackEndpoint> Discover(string stateDir) {
        var ccProcesses = new HashSet<int>();
        foreach (var name in new[] { "cc-switch", "cc_switch" })
            foreach (var process in Process.GetProcessesByName(name))
                using (process) ccProcesses.Add(process.Id);
        var owners = Owners();
        var found = SelectTargets(stateDir, owners, ccProcesses, Identity);
        var docker = LoopbackDocker.Detect(stateDir, owners);
        if (docker != null) found.Add(docker);
        found.AddRange(LoopbackDocker.MemoryTargets(stateDir, owners));
        return found;
    }

    static bool SameProcess(LoopbackEndpoint a, LoopbackEndpoint b) {
        return a != null && b != null && a.Pid == b.Pid && a.Started == b.Started &&
               String.Equals(a.Program, b.Program, StringComparison.OrdinalIgnoreCase);
    }

    static bool VenvMatches(string launcher, string child) {
        if (!SafeFile(launcher) || !SafeFile(child)) return false;
        var scripts = Directory.GetParent(launcher);
        if (scripts.Parent == null || !String.Equals(scripts.Name, "Scripts", StringComparison.OrdinalIgnoreCase)) return false;
        var cfg = Path.Combine(scripts.Parent.FullName, "pyvenv.cfg");
        try {
            if (!SafeFile(cfg) || new FileInfo(cfg).Length > 16384) return false;
            string home = null;
            foreach (string line in File.ReadLines(cfg)) {
                int split = line.IndexOf('=');
                if (split <= 0 || !String.Equals(line.Substring(0, split).Trim(), "home", StringComparison.OrdinalIgnoreCase)) continue;
                if (home != null) return false;
                home = line.Substring(split + 1).Trim();
            }
            return home != null && String.Equals(home.TrimEnd('\\'), Path.GetDirectoryName(child), StringComparison.OrdinalIgnoreCase);
        } catch (IOException) { return false; }
          catch (UnauthorizedAccessException) { return false; }
    }

    // Only local-server.json pins both the launcher and the listening port. Never search unrelated descendants.
    static LoopbackEndpoint RedirectedLocal(LoopbackEndpoint local, LoopbackEndpoint bridge,
            Dictionary<int,int> owners, Func<int, LoopbackEndpoint> identify) {
        int pid;
        if (local == null || local.Program == null || !owners.TryGetValue(local.Port, out pid) ||
            pid <= 0 || owners.ContainsValue(local.Pid) ||
            (bridge != null && (bridge.Pid == pid || bridge.Pid == local.Pid))) return null;
        var launcher = identify(local.Pid);
        if (!SameProcess(local, launcher) || !ValidName("local", launcher.Program)) return null;
        var child = identify(pid);
        if (child == null || child.Pid != pid || child.ParentPid != local.Pid || child.Started <= local.Started ||
            !ValidName("local", child.Program) || !VenvMatches(launcher.Program, child.Program)) return null;
        return new LoopbackEndpoint { Kind = "local", Pid = pid, Started = child.Started,
            Port = local.Port, Program = child.Program, Launcher = local };
    }

    internal static List<LoopbackEndpoint> SelectTargets(string dir, Dictionary<int, int> owners,
            HashSet<int> ccProcesses, Func<int, LoopbackEndpoint> identify) {
        var matches = new List<LoopbackEndpoint>();
        var records = new[] { Record(dir, "bridge", "host-pair-daemon.json"), Record(dir, "local", "local-server.json") };
        foreach (var group in owners.Where(pair => pair.Value > 0).GroupBy(pair => pair.Value)) {
            bool cc = ccProcesses.Contains(group.Key);
            if (!cc && !records.Any(r => r != null && r.Pid == group.Key)) continue;
            var actual = identify(group.Key);
            if (actual == null || actual.Pid != group.Key) continue;
            if (cc && ValidName("cc", actual.Program)) {
                foreach (var binding in group)
                    matches.Add(new LoopbackEndpoint { Kind = "cc", Program = actual.Program, Pid = actual.Pid,
                                                       Started = actual.Started, Port = binding.Key });
                continue;
            }
            var registered = records.Where(r => r != null && r.Pid == actual.Pid && r.Started == actual.Started).ToArray();
            if (registered.Length != 1 || !ValidName(registered[0].Kind, actual.Program)) continue;
            var entry = registered[0];
            if (entry.Kind == "bridge" && entry.RecordedBridgePort == 0) {
                if (group.Count() != 1) continue;
                entry.Port = group.Single().Key;
            } else if (!group.Any(pair => pair.Key == entry.Port)) continue;
            entry.Program = actual.Program;
            matches.Add(entry);
        }
        var redirected = RedirectedLocal(records[1], records[0], owners, identify);
        if (redirected != null) matches.Add(redirected);
        return matches.OrderBy(e => e.Port).ToList();
    }

    internal static bool StillOwns(LoopbackEndpoint e) {
        return StillOwns(e, Owners(), Identity);
    }

    internal static bool StillOwns(LoopbackEndpoint e, Dictionary<int,int> owners, Func<int, LoopbackEndpoint> identify) {
        int pid;
        if (e == null || e.Pid <= 0) return false;
        if (!owners.TryGetValue(e.Port, out pid) || pid != e.Pid) return false;
        if (e.Kind == "docker") {
            if (e.IsMemory)
                return LoopbackDocker.MemoryTargets(e.StateDir, owners).Any(t => t.Port == e.Port &&
                    t.MemoryPort == e.MemoryPort && t.ContainerId == e.ContainerId && SameProcess(e,t));
            var current = LoopbackDocker.Detect(e.StateDir, owners);
            return SameProcess(e, current) && e.Port == current.Port && e.ContainerId == current.ContainerId;
        }
        if (e.Launcher != null) {
            var current = SelectTargets(e.Launcher.StateDir, owners, new HashSet<int>(), identify);
            return current.Any(t => t.Kind == "local" && t.Port == e.Port &&
                               SameProcess(e, t) && SameProcess(e.Launcher, t.Launcher));
        }
        if (e.Kind == "bridge") {
            if (e.RecordedBridgePort == 0 && owners.Values.Count(owner => owner == pid) != 1) return false;
            if (e.StateDir != null || e.RecordedBridgePort != 0) {
                var record = Record(e.StateDir, "bridge", "host-pair-daemon.json");
                if (record == null || record.Pid != pid || record.Started != e.Started ||
                    record.RecordedBridgePort != e.RecordedBridgePort ||
                    (e.RecordedBridgePort != 0 && e.RecordedBridgePort != e.Port)) return false;
            }
        }
        var actual = identify(pid);
        return SameProcess(e, actual) && ValidName(e.Kind, actual.Program);
    }

    internal static bool Connect(int port) {
        if (port < 1 || port > 65535) return false;
        using (var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp)) {
            try {
                var result = socket.BeginConnect(IPAddress.Loopback, port, null, null);
                using (var ready = result.AsyncWaitHandle) {
                    if (!ready.WaitOne(900)) return false;
                    socket.EndConnect(result);
                    return socket.Connected;
                }
            } catch (SocketException) { return false; }
        }
    }
}
