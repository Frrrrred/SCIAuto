// The Windows OpenSSH client invokes this executable once, without a shell.
// Only consume a password prompt. Host-key decisions must stay in the workbench.
using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;

internal static class SshPasswordPrompt {
    static int Main(string[] args) {
        if (args.Length != 1 || !args[0].TrimEnd().EndsWith("password:", StringComparison.OrdinalIgnoreCase))
            return 1;
        int port;
        string nonce = Environment.GetEnvironmentVariable("SCIAUTO_PROMPT_NONCE");
        if (nonce == null || nonce.Length != 64 ||
            !Int32.TryParse(Environment.GetEnvironmentVariable("SCIAUTO_PROMPT_PORT"), out port) ||
            port < 1 || port > 65535) return 1;
        try {
            using (var client = new TcpClient(AddressFamily.InterNetwork)) {
                client.ReceiveTimeout = client.SendTimeout = 4000;
                client.Connect(IPAddress.Loopback, port);
                return Respond(client.GetStream(), nonce);
            }
        } catch (IOException) { return 1; }
          catch (SocketException) { return 1; }
    }

    static int Respond(NetworkStream channel, string nonce) {
        byte[] token = Encoding.ASCII.GetBytes(nonce + "\n");
        channel.Write(token, 0, token.Length);
        var bytes = new byte[4097];
        try {
            int count = 0, read;
            while ((read = channel.Read(bytes, count, bytes.Length - count)) > 0) {
                count += read;
                if (count == bytes.Length) return 1;
            }
            if (count == 0) return 1;
            bytes[count] = (byte)'\n';
            using (var output = Console.OpenStandardOutput()) output.Write(bytes, 0, count + 1);
            return 0;
        } finally {
            Array.Clear(bytes, 0, bytes.Length);
        }
    }
}
