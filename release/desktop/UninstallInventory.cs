// A narrow, read-only list for optional removal. Never enumerate the browser profile
// recursively. The maintenance transaction rechecks the selected bytes before moving.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

internal static class UninstallInventory {
    const uint DirectoryBit = 0x10, Redirected = 0x400, Offline = 0x1000;
    const ulong SimpleMagic = 0xfcfb6d1ba7725c30UL;
    const int MiB = 1024 * 1024;

    [StructLayout(LayoutKind.Sequential)]
    struct Info {
        internal uint Attributes, CreatedLow, CreatedHigh, ReadLow, ReadHigh,
            WrittenLow, WrittenHigh, Volume, SizeHigh, SizeLow, Links, IdHigh, IdLow;
    }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateFile(string name, uint access, FileShare share,
        IntPtr security, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out Info info);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetFileInformationByHandleEx(SafeFileHandle file, int kind,
        [Out] byte[] output, int length);

    static bool Ordinary(SafeFileHandle handle) {
        Info info;
        return Ordinary(handle, out info);
    }

    static bool Ordinary(SafeFileHandle handle, out Info info) {
        if (!GetFileInformationByHandle(handle, out info) || info.Links != 1 ||
            (info.Attributes & (DirectoryBit | Redirected | Offline)) != 0) return false;
        // FileStreamInfo describes all NTFS streams. Fail closed on unsupported
        // volumes, truncated results, or any named stream, including metadata.
        byte[] data = new byte[1024];
        return GetFileInformationByHandleEx(handle, 7, data, data.Length) &&
            BitConverter.ToInt32(data, 0) == 0 && BitConverter.ToInt32(data, 4) == 14 &&
            Encoding.Unicode.GetString(data, 24, 14) == "::$DATA";
    }

    internal static bool SingleFile(FileStream input) {
        string name = input.Name;
        return Path.IsPathRooted(name) && !name.StartsWith(@"\\", StringComparison.Ordinal) &&
            name.IndexOf(':', 2) < 0 && (File.GetAttributes(name) & FileAttributes.ReparsePoint) == 0 &&
            Ordinary(input.SafeFileHandle);
    }

    static void Require(bool ok) {
        if (!ok) throw new IOException("文件形态或内容无法确认为可清理项。");
    }

    // OPEN_REPARSE_POINT applies to the final component. Keep every directory
    // below the caller-checked state root open without delete sharing while in use.
    static SafeFileHandle Open(string path, bool directory, bool metadataOnly = false) {
        var handle = CreateFile(path, directory || metadataOnly ? 0x80U : 0x80000000U,
            directory ? FileShare.ReadWrite : FileShare.Read, IntPtr.Zero,
            3, directory ? 0x02200000U : 0x00200000U, IntPtr.Zero);
        if (!handle.IsInvalid) return handle;
        int code = Marshal.GetLastWin32Error();
        handle.Dispose();
        if (code == 2 || code == 3) return null;
        throw new IOException("无法安全读取清理候选项。");
    }

    // Only for known filenames below a directory held by Visit. Request
    // FILE_READ_ATTRIBUTES alone, even when the path is a configuration file.
    internal static long? MetadataLength(string path) {
        Require(Path.IsPathRooted(path) && !path.StartsWith(@"\\", StringComparison.Ordinal) &&
            path.IndexOf(':', 2) < 0);
        using (var handle = Open(path, false, true)) {
            if (handle == null) return null;
            Info info;
            Require(Ordinary(handle, out info) && info.SizeHigh <= Int32.MaxValue);
            return ((long)info.SizeHigh << 32) | info.SizeLow;
        }
    }

    internal static void Visit(string path, Action<string> action) {
        using (var dir = Open(path, true)) {
            if (dir == null) return;
            Info info;
            Require(GetFileInformationByHandle(dir, out info) &&
                (info.Attributes & (DirectoryBit | Redirected | Offline)) == DirectoryBit);
            action(path);
        }
    }

    static void VisitBelow(string parent, string relative, Action<string> action) {
        string[] parts = relative.Split(new[]{'\\'}, 2);
        Visit(Path.Combine(parent, parts[0]), folder => {
            if (parts.Length == 1) action(folder);
            else VisitBelow(folder, parts[1], action);
        });
    }

    sealed class Scan {
        readonly string root;
        readonly Action<string,string> record;
        readonly List<string> result = new List<string>();
        int examined, profiles;
        long total;

        internal Scan(string state, Action<string,string> callback) { root = state; record = callback; }

        void Check(string path, int limit, Action<BinaryReader> validate) {
            string relative = path.Substring(root.Length + 1);
            using (var handle = Open(path, false)) {
                if (handle == null) return;
                Require(Ordinary(handle));
                using (var reader = new BinaryReader(new FileStream(handle, FileAccess.Read))) {
                    long size = reader.BaseStream.Length;
                    total += size;
                    Require(size > 0 && size <= limit && total <= 512L*MiB && result.Count < 8192);
                    validate(reader);
                    if (record != null) {
                        reader.BaseStream.Position = 0;
                        using (var sha = SHA256.Create())
                            record(relative, BitConverter.ToString(sha.ComputeHash(reader.BaseStream))
                                .Replace("-", "").ToLowerInvariant());
                    }
                }
            }
            result.Add(relative);
        }

        void Bucket(string folder) {
            bool simple = false, recognized = false;
            Check(Path.Combine(folder, "index"), 16*MiB, reader => {
                simple = IsSimpleIndex(reader);
                recognized = true;
            });
            if (!recognized) return;
            foreach (string file in Directory.EnumerateFileSystemEntries(folder)) {
                Require(++examined <= 16384);
                string name = Path.GetFileName(file);
                if (simple && Regex.IsMatch(name, @"\A[0-9a-f]{16}_[01]\z"))
                    Check(file, 128*MiB, reader => SimpleEntry(reader, name));
                if (!simple && Regex.IsMatch(name, @"\Adata_[0-3]\z"))
                    Check(file, 128*MiB, reader => Block(reader, name[5]-'0'));
            }
            if (simple) Visit(Path.Combine(folder, "index-dir"),
                dir => Check(Path.Combine(dir, "the-real-index"), 4*MiB, RealIndex));
        }

        void Profile(string folder) {
            VisitBelow(folder, @"EBWebView\Default", profile => {
                foreach (var sub in new[]{@"Cache\Cache_Data", @"Code Cache\js", @"Code Cache\wasm", "GPUCache"})
                    VisitBelow(profile, sub, Bucket);
            });
        }

        void Cache(string state) {
            foreach (string path in Directory.EnumerateFileSystemEntries(state, "webview2*")) {
                Require(++examined <= 16384);
                if (!Regex.IsMatch(Path.GetFileName(path), @"\Awebview2(?:-[0-9a-f]{12})?\z")) continue;
                Require(++profiles <= 24);
                Visit(path, Profile);
            }
        }

        internal string[] Collect(string category) {
            if (category == "cache") Visit(root, Cache);
            else if (category == "logs") Visit(root, state => Check(Path.Combine(state, "desktop-startup.log"),
                8*MiB, reader => Startup(reader, state)));
            else throw new IOException("未知清理类别。");
            result.Sort(StringComparer.Ordinal);
            return result.ToArray();
        }
    }

    // Chromium net/disk_cache/simple/simple_version_upgrade.h and
    // blockfile/disk_format.h. Only the known on-disk versions are eligible.
    static bool IsSimpleIndex(BinaryReader reader) {
        long length = reader.BaseStream.Length;
        if (length == 24) {
            Require(reader.ReadUInt64() == SimpleMagic && reader.ReadUInt32() == 9 &&
                reader.ReadUInt32() <= 3 && reader.ReadUInt64() == 0);
            return true;
        }
        Require(reader.ReadUInt32() == 0xC103CAC3 && reader.ReadUInt32() == 0x30000);
        reader.BaseStream.Position = 28;
        uint slots = reader.ReadUInt32();
        if (slots == 0) slots = 65536;
        Require((slots & (slots-1)) == 0 && slots >= 1024 && length == 368 + 4L*slots);
        return false;
    }

    static void Block(BinaryReader reader, int id) {
        int[] sizes = {36, 256, 1024, 4096};
        Require(reader.ReadUInt32() == 0xC104CAC3 && reader.ReadUInt32() == 0x20000 &&
            reader.ReadInt16() == id);
        reader.BaseStream.Position = 12;
        int size = reader.ReadInt32(), used = reader.ReadInt32(), capacity = reader.ReadInt32();
        Require(size == sizes[id] && used >= 0 && used <= capacity && capacity <= 64896 &&
            reader.BaseStream.Length == 8192 + (long)size*capacity);
    }

    // Chromium Simple File v5. Confirm the key maps to this exact filename
    // and that both dense streams end at a committed SimpleFileEOF record.
    static long Footer(BinaryReader reader, long end, bool streamZero) {
        reader.BaseStream.Position = end - 24;
        Require(reader.ReadUInt64() == 0xf4fa6f45970d41d8UL);
        uint flags = reader.ReadUInt32();
        reader.ReadUInt32(); // Data CRC when the corresponding flag is present.
        uint size = reader.ReadUInt32();
        Require(flags <= 3 && (streamZero || (size == 0 && flags <= 1)) && reader.ReadUInt32() == 0);
        return end - 24 - size - ((flags & 2) == 0 ? 0 : 32);
    }

    static void SimpleEntry(BinaryReader reader, string name) {
        Require(reader.ReadUInt64() == SimpleMagic && reader.ReadUInt32() == 5);
        int count = reader.ReadInt32();
        reader.ReadUInt32(); // Chromium's internal 32-bit key hash.
        Require(count > 0 && count <= 65536 && reader.ReadUInt32() == 0);
        byte[] key = reader.ReadBytes(count);
        using (var hash = SHA1.Create()) {
            Require(key.Length == count && BitConverter.ToUInt64(hash.ComputeHash(key), 0)
                .ToString("x16", CultureInfo.InvariantCulture) == name.Substring(0, 16));
        }
        bool first = name[17] == '0';
        long position = Footer(reader, reader.BaseStream.Length, first);
        if (first) position = Footer(reader, position, false);
        Require(position >= 24 + count);
    }

    static void RealIndex(BinaryReader reader) {
        int size = reader.ReadInt32();
        uint expected = reader.ReadUInt32();
        Require(size >= 40 && size == reader.BaseStream.Length - 8 &&
            reader.ReadUInt64() == 0x656e74657220796fUL && reader.ReadUInt32() == 9);
        ulong count = reader.ReadUInt64();
        Require(count <= 16384 && size == 40 + 24L*(long)count);
        reader.BaseStream.Position = 8;
        uint crc = uint.MaxValue;
        foreach (byte value in reader.ReadBytes(size)) {
            crc ^= value;
            for (int i = 0; i < 8; i++) crc = (crc >> 1) ^ ((crc & 1) == 0 ? 0U : 0xedb88320U);
        }
        Require(~crc == expected);
    }

    // Desktop.LogStartup emits UTF-8 with a timestamp on each normal startup
    // line. Mixed records, arbitrary exception text and self-test logs stay put.
    static void Startup(BinaryReader reader, string state) {
        string text = new UTF8Encoding(false, true).GetString(reader.ReadBytes((int)reader.BaseStream.Length));
        Require(text.EndsWith("\r\n", StringComparison.Ordinal));
        var header = new Regex(@"\A\[([0-9:. -]{23})\] pid=[1-9][0-9]{0,9} desktop=[\w.-]{1,64} (.+)\z");
        var known = new Regex(@"\A(?:Starting primary desktop host \(trayMinimized=(?:True|False), openBrowser=(?:True|False)\)" +
            @"|Existing desktop instance detected for trayKey=[0-9a-f]{12}, signaling wakeEvent\." +
            @"|Workbench session refreshed in place\.|Local service exited unexpectedly\. Attempting recovery\." +
            @"|CoreWebView2 initialized \([0-9.]{5,40}\) dir=" + Regex.Escape(Path.Combine(state, "webview2")) +
            @"(?:-[a-f0-9]{12})?)\z");
        using (var lines = new StringReader(text)) {
            string line;
            while ((line = lines.ReadLine()) != null) {
                Require(line.Length <= 1024);
                Match m = header.Match(line);
                DateTime timestamp;
                Require(m.Success && DateTime.TryParseExact(m.Groups[1].Value, "yyyy-MM-dd HH:mm:ss.fff",
                    CultureInfo.InvariantCulture, DateTimeStyles.None, out timestamp) && known.IsMatch(m.Groups[2].Value));
            }
        }
    }

    internal static string[] Collect(string state, string category) {
        return Collect(state, category, null);
    }

    // Only consume callback results if the complete scan succeeds.
    internal static string[] Collect(string state, string category, Action<string,string> record) {
        try {
            Require(!String.IsNullOrEmpty(state) && Regex.IsMatch(state, @"\A[A-Za-z]:\\[^:]+$") &&
                Path.GetFullPath(state) == state && state.TrimEnd(' ', '.', '\\') == state);
            return new Scan(state, record).Collect(category);
        } catch (UnauthorizedAccessException e) { throw new IOException("无法读取清理候选目录。", e); }
          catch (ArgumentException e) { throw new IOException("清理候选路径或内容异常。", e); }
          catch (NotSupportedException e) { throw new IOException("不支持此清理候选路径。", e); }
          catch (CryptographicException e) { throw new IOException("无法确认缓存条目。", e); }
    }
}
