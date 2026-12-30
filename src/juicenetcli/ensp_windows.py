"""Check ownership of one local Windows eNSP console before sending any bytes."""
import ctypes
import socket
import struct
import sys
from ctypes import wintypes
from pathlib import PureWindowsPath

# MIB_TCPROW_OWNER_PID has six DWORDs. Addresses and the low port words are in network order.
_ROW = struct.Struct("<I4s4s4s4sI")
_LOOPBACK = socket.inet_aton("127.0.0.1")
_LISTEN, _ESTABLISHED = 2, 5


def _owner(table: bytes, port: int, client_port: int | None) -> int | None:
    if len(table) < 4:
        return None
    count = int.from_bytes(table[:4], "little")
    if count > (len(table) - 4) // _ROW.size:
        return None
    matches = []
    for n in range(count):
        state, local, lp, peer, rp, pid = _ROW.unpack_from(table, 4 + n * _ROW.size)
        if int.from_bytes(lp[:2], "big") != port:
            continue
        if client_port is None:
            if state == _LISTEN and local in (_LOOPBACK, bytes(4)):
                matches.append(pid)
        elif (state == _ESTABLISHED and local == peer == _LOOPBACK
              and int.from_bytes(rp[:2], "big") == client_port):
            matches.append(pid)
    return matches[0] if len(matches) == 1 else None


def _tcp_table(listening: bool) -> bytes:
    dll = ctypes.WinDLL("iphlpapi", use_last_error=True)
    query = dll.GetExtendedTcpTable
    query.argtypes = (wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG,
                      ctypes.c_int, wintypes.ULONG)
    query.restype = wintypes.DWORD
    size = wintypes.DWORD(16 * 1024)
    # TCP_TABLE_OWNER_PID_LISTENER or TCP_TABLE_OWNER_PID_CONNECTIONS
    for _ in range(4):
        if not 4 <= size.value <= 64 * 1024 * 1024:
            break
        data = ctypes.create_string_buffer(size.value)
        result = query(data, ctypes.byref(size), False, socket.AF_INET, 3 if listening else 4, 0)
        if result == 0:
            return data.raw
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER
            break
    raise OSError("TCP owner unavailable")


def _client_image(pid: int) -> bool:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD))
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return False
        return PureWindowsPath(path.value).name.lower() == "ensp_client.exe"
    finally:
        kernel.CloseHandle(handle)


def client_pid(port: int, client_port: int | None = None) -> int | None:
    """Check a listener or the server side of the exact loopback connection."""
    if sys.platform != "win32":
        return None
    pid = _owner(_tcp_table(client_port is None), port, client_port)
    return pid if pid and _client_image(pid) else None
