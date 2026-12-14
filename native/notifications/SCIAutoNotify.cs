using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using Windows.Data.Xml.Dom;
using Windows.UI.Notifications;

namespace SCIAuto.Notifications {
    [ComVisible(true), Guid("53E31837-6600-4A81-9395-75CFFE746F94"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface INotificationActivationCallback {
        void Activate([MarshalAs(UnmanagedType.LPWStr)] string app, [MarshalAs(UnmanagedType.LPWStr)] string token, IntPtr data, uint count);
    }

    [ComVisible(true), Guid("A9E54816-BE28-4D41-BABF-66E924B9328C"), ClassInterface(ClassInterfaceType.None)]
    public sealed class Activation : INotificationActivationCallback {
        public void Activate(string app, string token, IntPtr data, uint count) {
            if (app != Program.AppId || !Program.Valid(token)) throw new ArgumentException("Invalid SCIAuto notification");
            DirectoryInfo root = new FileInfo(Assembly.GetExecutingAssembly().Location).Directory.Parent.Parent.Parent.Parent;
            string script = Path.Combine(root.FullName, "tools", "local_edition.py");
            var info = new ProcessStartInfo(Program.Python, "-I -B \"" + script + "\" --root \"" + root.FullName + "\" notify-open " + token);
            info.WorkingDirectory = root.FullName;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            using (Process child = Process.Start(info)) {}
            Program.Clicked.Set();
        }
    }

    internal static class Program {
        internal const string AppId = "SCIAuto.Local.Notifications";
        [DllImport("shell32.dll", CharSet=CharSet.Unicode)]
        static extern int SetCurrentProcessExplicitAppUserModelID(string appId);
        internal static string Python;
        internal static readonly AutoResetEvent Clicked = new AutoResetEvent(false);
        internal static bool Valid(string text) {return text != null && Regex.IsMatch(text, @"\A[a-f0-9]{32}\z");}

        static void Serve(string python) {
            Python = Path.GetFullPath(python);
            var registration = new RegistrationServices();
            int cookie = registration.RegisterTypeForComClients(typeof(Activation), RegistrationClassContext.LocalServer, RegistrationConnectionType.MultipleUse);
            try {while (Clicked.WaitOne(15000)) {}}
            finally {registration.UnregisterTypeForComClients(cookie);}
        }

        static int CheckSetting(ToastNotifier notifier) {
            NotificationSetting setting = notifier.Setting;
            if (setting == NotificationSetting.Enabled) return 0;
            Console.Error.WriteLine(setting);
            return 3;
        }

        static int Publish(string token, string status) {
            if (!Valid(token) || (status != "done" && status != "failed")) throw new ArgumentException();
            string title = status == "done" ? "任务完成" : "任务失败";
            string xml = "<toast launch=\"" + token + "\"><visual><binding template=\"ToastGeneric\"><text>" + title +
                "</text><text>SCIAuto · " + token.Substring(0,12) + "</text></binding></visual><audio silent=\"true\"/></toast>";
            var document = new XmlDocument();
            document.LoadXml(xml);
            var notice = new ToastNotification(document) {Tag=token.Substring(0,16), Group="SCIAuto"};
            var publisher = ToastNotificationManager.CreateToastNotifier(AppId);
            int availability = CheckSetting(publisher);
            if (availability != 0) return availability;
            publisher.Show(notice);
            return 0;
        }

        [MTAThread]
        static int Main(string[] args) {
            try {
                Marshal.ThrowExceptionForHR(SetCurrentProcessExplicitAppUserModelID(AppId));
                if (args.Length >= 2 && args[0] == "--serve") Serve(args[1]);
                else if (args.Length == 2 && args[0] == "--shortcut") Shortcut.Create(args[1]);
                else if (args.Length == 3 && args[0] == "--publish") return Publish(args[1], args[2]);
                else if (args.Length == 1 && args[0] == "--setting") return CheckSetting(ToastNotificationManager.CreateToastNotifier(AppId));
                else if (args.Length == 1 && args[0] == "--clear") ToastNotificationManager.History.Clear(AppId);
                else return 2;
                return 0;
            } catch (Exception error) {Console.Error.WriteLine(error.ToString()); return 1;}
        }
    }
}

