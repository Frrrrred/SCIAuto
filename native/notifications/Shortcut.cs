using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

namespace SCIAuto.Notifications {
    [StructLayout(LayoutKind.Sequential)] struct PropertyKey {
        public Guid format; public uint id;
        public PropertyKey(uint key) {format=new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");id=key;}
    }
    [StructLayout(LayoutKind.Explicit, Size=24)] struct PropValue {
        [FieldOffset(0)] public ushort type;
        [FieldOffset(8)] public IntPtr data;
    }
    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore {
        void GetCount(out uint count); void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropValue value);
        void SetValue(ref PropertyKey key, ref PropValue value); void Commit();
    }
    [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellLink {
        void GetPath(IntPtr path,int size,IntPtr findData,uint flags); void GetIDList(out IntPtr pidl); void SetIDList(IntPtr pidl);
        void GetDescription(IntPtr text,int max); void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetWorkingDirectory(IntPtr path,int max); void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string path);
        void GetArguments(IntPtr text,int max); void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetHotkey(out short key); void SetHotkey(short key); void GetShowCmd(out int show); void SetShowCmd(int show);
        void GetIconLocation(IntPtr path,int max,out int index); void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path,int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path,uint reserved);void Resolve(IntPtr hwnd,uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
    }
    internal static class Shortcut {
        internal static void Create(string file) {
            var type = Type.GetTypeFromCLSID(new Guid("00021401-0000-0000-C000-000000000046"));
            object obj = Activator.CreateInstance(type);
            try {
                var link=(IShellLink)obj;
                string exePath=Assembly.GetExecutingAssembly().Location;
                link.SetPath(exePath);
                string icoPath=Path.Combine(Path.GetDirectoryName(exePath) ?? "", "SCIAutoTray.ico");
                if (File.Exists(icoPath)) link.SetIconLocation(icoPath, 0);
                link.SetDescription("SCIAuto 任务通知");
                var props=(IPropertyStore)obj;
                Set(props, 5, 31, Marshal.StringToCoTaskMemUni(Program.AppId));
                IntPtr cls = Marshal.AllocCoTaskMem(16);
                Marshal.Copy(typeof(Activation).GUID.ToByteArray(),0,cls,16);
                Set(props, 26, 72, cls);
                props.Commit();
                ((IPersistFile)obj).Save(file,true);
            } finally {Marshal.FinalReleaseComObject(obj);}
        }
        static void Set(IPropertyStore props, uint id, ushort type, IntPtr data) {
            try {var key=new PropertyKey(id);var value=new PropValue {type=type,data=data};props.SetValue(ref key,ref value);}
            finally {Marshal.FreeCoTaskMem(data);}
        }
    }
}

