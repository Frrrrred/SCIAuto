"""Bind a Windows loopback connection to the selected CCSwitch executable."""

import ctypes as ct
import os
import socket
import struct
from pathlib import Path

from .route_policy import verified_binary_sha256

class ManagerIdentityError(RuntimeError):
    pass


def _port(network_dword):
    return socket.ntohs(network_dword & 0xffff)


def _address(value):
    return socket.inet_ntoa(struct.pack("<I", value))


if os.name == "nt":
    from ctypes import wintypes as wt

    def _function(dll, name, args, result):
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
        return fn

    _KERNEL = ct.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    _IPHLPAPI = ct.WinDLL("iphlpapi", use_last_error=True, winmode=0x800)
    _GET_TCP_TABLE = _function(
        _IPHLPAPI, "GetExtendedTcpTable", [ct.c_void_p, ct.POINTER(wt.DWORD), wt.BOOL, wt.ULONG, ct.c_int, wt.ULONG], wt.DWORD
    )
    _OPEN_PROCESS = _function(_KERNEL, "OpenProcess", [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)
    _QUERY_IMAGE = _function(
        _KERNEL, "QueryFullProcessImageNameW", [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)], wt.BOOL
    )
    _WAIT_SINGLE = _function(_KERNEL, "WaitForSingleObject", [wt.HANDLE, wt.DWORD], wt.DWORD)
    _CLOSE_HANDLE = _function(_KERNEL, "CloseHandle", [wt.HANDLE], wt.BOOL)


class WindowsTCP:
    def __init__(self):
        if os.name != "nt":
            raise ManagerIdentityError("Windows endpoint verification requires Windows")
        self.table = _GET_TCP_TABLE
        self.open_process = _OPEN_PROCESS
        self.get_image = _QUERY_IMAGE
        self.wait = _WAIT_SINGLE
        self.close = _CLOSE_HANDLE

    def tcp_rows(self):
        size = wt.DWORD()
        status = self.table(None, ct.byref(size), False, socket.AF_INET, 5, 0)
        for _ in range(4):
            if status != 122 or not 4 <= size.value <= 16 * 1024 * 1024:
                raise ManagerIdentityError("cannot obtain the Windows TCP owner table")
            buffer = ct.create_string_buffer(size.value)
            status = self.table(buffer, ct.byref(size), False, socket.AF_INET, 5, 0)
            if status == 0:
                break
        else:
            raise ManagerIdentityError("Windows TCP owner table changed repeatedly")
        count, = struct.unpack_from("<I", buffer)
        if 4 + count * 24 > size.value:
            raise ManagerIdentityError("invalid Windows TCP owner table")
        for i in range(count):
            state, local, port, remote, remote_port, pid = struct.unpack_from("<6I", buffer, 4 + 24 * i)
            yield state, _address(local), _port(port), _address(remote), _port(remote_port), pid

    def image_path(self, handle):
        name = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(name))
        if not self.get_image(handle, 0, name, ct.byref(length)):
            raise ct.WinError(ct.get_last_error())
        return Path(name.value)

    def process_path(self, pid):
        handle = self.open_process(0x1000, False, pid)
        if not handle:
            return None
        try:
            return self.image_path(handle)
        except OSError:
            return None
        finally:
            self.close(handle)

    def loopback_images(self):
        for state, local, port, _, _, pid in self.tcp_rows():
            if state == 2 and local == "127.0.0.1":
                yield self.process_path(pid), port


class WindowsManager(WindowsTCP):
    def __init__(self, image, sha256, port):
        if not 1 <= port <= 65535:
            raise ValueError("invalid port")
        try:
            self.image = Path(image).resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ManagerIdentityError("configured model service executable was not found") from error
        self.sha256 = sha256.lower()
        self.port = port
        self.handle = None
        super().__init__()

    def _rows(self):
        for state, local, port, remote, peer, pid in self.tcp_rows():
            if port == self.port:
                yield state, local, remote, peer, pid

    def _listener_pid(self):
        listeners = [(local, pid) for state, local, _, _, pid in self._rows() if state == 2]
        if len(listeners) != 1 or listeners[0][0] != "127.0.0.1":
            raise ManagerIdentityError("expected one IPv4 loopback listener on the selected port")
        return listeners[0][1]

    def __enter__(self):
        self.pid = self._listener_pid()
        self.handle = self.open_process(0x101000, False, self.pid)
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        try:
            if self.image_path(self.handle).resolve(strict=True) != self.image:
                raise ManagerIdentityError("listener belongs to a different executable")
            digest = verified_binary_sha256(self.image)
            if digest != self.sha256:
                raise ManagerIdentityError("CCSwitch executable differs from selected build")
            self.check_listener()
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def check_listener(self):
        if not self.handle or self.wait(self.handle, 0) != 258 or self._listener_pid() != self.pid:
            raise ManagerIdentityError("original CCSwitch process or listener changed")

    def check_peer(self, local_port):
        self.check_listener()
        peer_pids = [pid for state, local, remote, remote_port, pid in self._rows()
                     if state == 5 and local == remote == "127.0.0.1" and remote_port == local_port]
        if peer_pids != [self.pid]:
            raise ManagerIdentityError("connected socket has an unexpected server owner")

    def __exit__(self, *args):
        if self.handle:
            if not self.close(self.handle):
                raise ct.WinError(ct.get_last_error())
            self.handle = None
