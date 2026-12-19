using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32;

// Match exactly one unmanaged installation from the desktop package family.
// Do not remove MSI keys, use cached files as a source, or change Windows policy.
internal static class LegacyMigration {
    const uint UserUnmanaged = 2, UnknownProduct = 1605;
    const int Local = 3, Absent = 2;
    const string Family = "{07E68A26-09EB-4F98-9A5C-F52A23C622EC}";
    [DllImport("msi.dll",CharSet=CharSet.Unicode)]
    static extern uint MsiEnumRelatedProducts(string upgradeCode,uint reserved,uint index,StringBuilder code);
    // windows_package.guid("component-SCIAuto.exe")
    const string DesktopComponent = "{6CD88C9A-A526-5ABF-AAEF-8E6894688DC8}";
    [DllImport("msi.dll",CharSet=CharSet.Unicode)]
    static extern uint MsiGetProductInfoEx(string code,string sid,uint context,string prop,StringBuilder value,ref uint size);
    [DllImport("msi.dll",CharSet=CharSet.Unicode)]
    static extern int MsiGetComponentPathEx(string code,string component,string sid,uint context,StringBuilder path,ref uint size);
    [DllImport("msi.dll",CharSet=CharSet.Unicode)]
    static extern uint MsiBeginTransaction(string name,uint flags,out uint handle,out IntPtr changed);
    [DllImport("msi.dll",CharSet=CharSet.Unicode)]
    static extern uint MsiConfigureProductEx(string code,int level,int state,string options);
    [DllImport("msi.dll")] static extern uint MsiSetInternalUI(uint level,IntPtr owner);
    [DllImport("msi.dll")] static extern uint MsiEndTransaction(uint state);
    [DllImport("msi.dll")] static extern uint MsiCloseHandle(uint handle);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);

    internal static bool CanOffer(string[] args, bool eligible, bool user) {
        return args.Length==0 && eligible && !user;
    }

    internal static bool ValidRequest(string[] args) {
        if (args.Contains("--repair"))
            return args.Length==1 || (args.Length==2 && args.Contains("--quiet"));
        return !args.Contains("--migrate") || (args.Length==2 && args.Contains("--quiet"));
    }

    // Match windows_package.guid("desktop-x64-" + version). UUIDv5 uses network
    // byte order, unlike Guid.ToByteArray() on Windows.
    internal static string ProductCode(string version) {
        string hex=new Guid(Family).ToString("N");
        var ns=Enumerable.Range(0,16).Select(i=>Convert.ToByte(hex.Substring(i*2,2),16));
        using (var sha=SHA1.Create()) {
            var digest=sha.ComputeHash(ns.Concat(Encoding.UTF8.GetBytes("desktop-x64-"+version)).ToArray());
            digest[6]=(byte)((digest[6]&15)|0x50);
            digest[8]=(byte)((digest[8]&63)|0x80);
            return new Guid(BitConverter.ToString(digest,0,16).Replace("-","")).ToString("B").ToUpperInvariant();
        }
    }

    internal static bool Historical(string code,string version,Version target) {
        Version old;
        return Version.TryParse(version,out old) && old.Build>=0 && old.Revision<0 &&
            old.ToString(3)==version && old < new Version(target.Major,target.Minor,target.Build) &&
            String.Equals(ProductCode(version),code,StringComparison.OrdinalIgnoreCase);
    }

    internal sealed class SourceChanged : IOException {
        internal SourceChanged() : base("已安装的版本发生变化，请重新打开安装包。") {}
    }

    internal static string Unique(IEnumerable<string> products,string current,bool installed) {
        if (installed) products=new[]{current}.Concat(products);
        var ids=products.Distinct(StringComparer.OrdinalIgnoreCase).Take(2).ToArray();
        if (ids.Length>1) throw new IOException("检测到多份 SCIAuto 安装，请先在 Windows 设置中核对版本。");
        if (!installed && ids.Contains(current,StringComparer.OrdinalIgnoreCase))
            throw new IOException("MSI 登记与安装状态不一致，请先用原安装包修复。");
        return ids.SingleOrDefault();
    }

    static IEnumerable<string> Related() {
        for (uint index=0;;index++) {
            var id=new StringBuilder(39);
            uint result=MsiEnumRelatedProducts(Family,0,index,id);
            if (result==259) yield break; // ERROR_NO_MORE_ITEMS
            Check(result,"查找旧版 MSI");
            yield return id.ToString();
        }
    }

    internal static string Find(string current,bool installed,out string previous) {
        previous=null;
        var code=Unique(Related(),current,installed);
        if (code==null || code==current) return code;
        previous=Property(code,"VersionString");
        if (!Historical(code,previous,typeof(Setup).Assembly.GetName().Version) || !Eligible(code))
            throw new IOException("发现其他版本的 SCIAuto，无法确认可安全迁移。");
        return code;
    }

    internal static bool Owned(string name,string publisher,int state,string path) {
        return name=="SCIAuto" && publisher=="SCIAuto" && state==Local &&
            String.Equals(path,Path.Combine(Setup.InstallDirectory,"SCIAuto.exe"),StringComparison.OrdinalIgnoreCase);
    }

    static string Property(string code,string name) {
        var result=new StringBuilder(512);
        uint length=(uint)result.Capacity;
        return MsiGetProductInfoEx(code,null,UserUnmanaged,name,result,ref length)==0 ? result.ToString() : null;
    }

    static bool NoOtherRegistration(string code,uint context) {
        uint length=0;
        return MsiGetProductInfoEx(code,null,context,"State",null,ref length)==UnknownProduct;
    }

    static bool RollbackDisabled(RegistryKey hive) {
        using (var policy=hive.OpenSubKey(@"Software\Policies\Microsoft\Windows\Installer"))
            return policy!=null && !Object.Equals(policy.GetValue("DisableRollback",0),0);
    }

    internal static bool Eligible(string code) {
        try {
            if (String.IsNullOrEmpty(code) || Property(code,"State")!="5") return false;
            if (!NoOtherRegistration(code,1) || !NoOtherRegistration(code,4)) return false;
            if (RollbackDisabled(Registry.CurrentUser) || RollbackDisabled(Registry.LocalMachine)) return false;
            var path=new StringBuilder(1024);
            uint length=(uint)path.Capacity;
            int state=MsiGetComponentPathEx(code,DesktopComponent,null,UserUnmanaged,path,ref length);
            return Owned(Property(code,"InstalledProductName"),Property(code,"Publisher"),state,path.ToString())
                && File.Exists(path.ToString());
        } catch (UnauthorizedAccessException) { return false; }
        catch (System.Security.SecurityException) { return false; }
        catch (IOException) { return false; }
    }

    static void Check(uint result,string operation) {
        if (result!=0) throw new IOException(operation+"未完成。Windows Installer 错误代码 "+result+"。");
    }

    static void Preflight(string code) {
        string previous;
        if (Find(Setup.ReadEmbeddedProductCode(),Setup.MsiInstalled(),out previous)!=code ||
            !Eligible(code) || (UserRegistration.Registered && !UserRegistration.Pending(code)))
            throw new IOException("无法确认旧版的安装归属或回滚支持。请重新打开安装程序。");
        if (!UserRegistration.SafeToMigrate())
            throw new IOException("快捷方式已指向其他内容。请先移开同名快捷方式。");
        string app=UserInstall.SafePath(Setup.InstallDirectory,"SCIAuto.exe");
        try { using (File.Open(app,FileMode.Open,FileAccess.Read,FileShare.None)) { } }
        catch (IOException) { throw new IOException("旧版正在使用。请保存工作并退出 SCIAuto 后重试。"); }
    }

    // Keep the owner thread and both handles alive until the new shortcuts, registration,
    // desktop binary and every application file have been checked. Commit is the last write.
    internal static void Transfer(string code,Action<string> report,Action<Action> publish) {
        Preflight(code);
        uint transaction=0;
        IntPtr changed=IntPtr.Zero;
        uint ui=MsiSetInternalUI(2,IntPtr.Zero);
        try {
            Check(MsiBeginTransaction("SCIAuto-"+Guid.NewGuid().ToString("N"),0,out transaction,out changed),"准备迁移");
            try {
                report("正在迁移旧版 MSI，保留项目和工作台配置…");
                Check(MsiConfigureProductEx(code,0,Absent,"REMOVE=ALL REBOOT=ReallySuppress"),"迁移旧版");
                if (Property(code,"State")=="5" || File.Exists(Path.Combine(Setup.InstallDirectory,"SCIAuto.exe")))
                    throw new IOException("旧版仍在使用，迁移已中止。");
                publish(() => Check(MsiEndTransaction(1),"确认迁移"));
            } catch (Exception failure) {
                report("正在还原旧版应用和快捷方式…");
                uint rolledBack=MsiEndTransaction(0);
                if (rolledBack!=0 || !Eligible(code))
                    throw new IOException("无法确认旧版已还原。请用原 MSI 修复安装。",failure);
                throw;
            }
        } finally {
            if (transaction!=0) MsiCloseHandle(transaction);
            if (changed!=IntPtr.Zero) CloseHandle(changed);
            MsiSetInternalUI(ui,IntPtr.Zero);
        }
    }
}
