"""One IPv4 loopback socket for the Windows tray's real HTTP client tests."""

import base64
import socket
import sys


def main():
    response = base64.b64decode(sys.stdin.buffer.readline(65536).strip(), validate=True)
    if not response.startswith(b"HTTP/1.1 "):
        raise ValueError("Expected HTTP test response")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(4)
        print(listener.getsockname()[1], flush=True)
        conn, _ = listener.accept()
    with conn:
        conn.settimeout(2)
        request = bytearray()
        while b"\r\n\r\n" not in request:
            chunk = conn.recv(4096)
            if not chunk or len(request) + len(chunk) > 65536:
                raise ValueError("Invalid HTTP probe headers")
            request.extend(chunk)
        conn.sendall(response)
    # The C# harness checks the raw request before accepting a result.
    print(base64.b64encode(request).decode("ascii"), flush=True)


if __name__ == "__main__":
    main()
