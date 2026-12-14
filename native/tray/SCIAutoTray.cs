using System;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Windows.Forms;

internal static class SCIAutoTray {
    [STAThread]
    private static void Main(string[] args) {
        Application.EnableVisualStyles();
        using (var form = new Control())
        using (var icon = new Icon(args[0]))
        using (var menu = new ContextMenuStrip())
        using (var tray = new NotifyIcon()) {
            var handle = form.Handle;
            menu.Items.Add("打开 SCIAuto", null, (s,e) => Console.WriteLine("show"));
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("退出 SCIAuto", null, (s,e) => Console.WriteLine("quit"));
            tray.Text = "SCIAuto";
            tray.Icon = icon;
            tray.ContextMenuStrip = menu;
            tray.MouseClick += (s,e) => { if (e.Button == MouseButtons.Left) Console.WriteLine("show"); };
            tray.Visible = args[1] == "on";
            var reader = new Thread(() => ReadCommands(form,tray));
            reader.IsBackground = true;
            reader.Start();
            Console.WriteLine(tray.Visible ? "on" : "off");
            try { Application.Run(); }
            finally { tray.Visible = false; }
        }
    }
    private static void ReadCommands(Control form, NotifyIcon tray) {
        try {
            string line;
            while ((line = Console.ReadLine()) != null) {
                bool enabled = line == "on";
                form.Invoke((Action)(() => {
                    tray.Visible = enabled;
                    Console.WriteLine(tray.Visible ? "on" : "off");
                }));
            }
        } catch (IOException) { }
          catch (InvalidOperationException) { }
        try { form.BeginInvoke((Action)Application.ExitThread); }
        catch (InvalidOperationException) { }
    }
}
