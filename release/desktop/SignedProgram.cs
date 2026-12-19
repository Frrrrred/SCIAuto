using System;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;

internal static class SignedProgram {
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct TrustFile {
        internal uint size;
        [MarshalAs(UnmanagedType.LPWStr)] internal string file;
        internal IntPtr handle, subject;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct TrustData {
        internal uint size;
        internal IntPtr policy, client;
        internal uint ui, revocation, choice;
        internal IntPtr file;
        internal uint action;
        internal IntPtr state, url;
        internal uint flags, context;
        internal IntPtr signature;
    }
    [DllImport("wintrust.dll",ExactSpelling=true)]
    static extern int WinVerifyTrust(IntPtr owner, ref Guid policy, ref TrustData data);

    internal static bool PublishedBy(string path,string publisher) {
        var policy=new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
        var file=new TrustFile { size=(uint)Marshal.SizeOf(typeof(TrustFile)), file=path };
        var data=new TrustData {
            size=(uint)Marshal.SizeOf(typeof(TrustData)), ui=2, choice=1, // No UI, verify a file.
            flags=0x1000, // WTD_CACHE_ONLY_URL_RETRIEVAL, no external certificate requests.
            file=Marshal.AllocHGlobal((int)file.size)
        };
        try {
            Marshal.StructureToPtr(file,data.file,false);
            if (WinVerifyTrust(new IntPtr(-1),ref policy,ref data)!=0) return false;
            using (var signer=X509Certificate.CreateFromSignedFile(path))
            using (var cert=new X509Certificate2(signer))
                return cert.GetNameInfo(X509NameType.SimpleName,false).TrimEnd('.')==publisher;
        } finally {
            Marshal.DestroyStructure(data.file,typeof(TrustFile));
            Marshal.FreeHGlobal(data.file);
        }
    }
}
