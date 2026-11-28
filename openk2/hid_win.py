"""Zero-dependency Windows USB HID driver using native setupapi.dll, hid.dll, and kernel32.dll.

No third-party libraries or vendor DLLs required. Uses overlapped I/O with explicit
timeouts so reads never hang on unplug or shutdown.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from dataclasses import dataclass
from typing import List, Optional

from .protocol import (
    DEVICE_SPECS_BY_PID,
    WITRN_VID,
    build_flash_read_cmd,
    decode_firmware_version,
    decode_sn_bytes,
    parse_flash_read_response,
)

if sys.platform != "win32":
    raise RuntimeError("hid_win.py only runs on Windows")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
hid_dll = ctypes.WinDLL("hid", use_last_error=True)

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
DIGCF_PRESENT = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000

ERROR_IO_PENDING = 997
ERROR_NO_MORE_ITEMS = 259
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
HIDP_STATUS_SUCCESS = 0x00110000


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wt.ULONG),
        ("VendorID", wt.USHORT),
        ("ProductID", wt.USHORT),
        ("VersionNumber", wt.USHORT),
    ]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.USHORT),
        ("NumberInputButtonCaps", wt.USHORT),
        ("NumberInputValueCaps", wt.USHORT),
        ("NumberInputDataIndices", wt.USHORT),
        ("NumberOutputButtonCaps", wt.USHORT),
        ("NumberOutputValueCaps", wt.USHORT),
        ("NumberOutputDataIndices", wt.USHORT),
        ("NumberFeatureButtonCaps", wt.USHORT),
        ("NumberFeatureValueCaps", wt.USHORT),
        ("NumberFeatureDataIndices", wt.USHORT),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


# Function signatures
hid_dll.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
hid_dll.HidD_GetHidGuid.restype = None

hid_dll.HidD_GetAttributes.argtypes = [wt.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
hid_dll.HidD_GetAttributes.restype = wt.BOOLEAN

hid_dll.HidD_GetManufacturerString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid_dll.HidD_GetManufacturerString.restype = wt.BOOLEAN

hid_dll.HidD_GetProductString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid_dll.HidD_GetProductString.restype = wt.BOOLEAN

hid_dll.HidD_GetSerialNumberString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid_dll.HidD_GetSerialNumberString.restype = wt.BOOLEAN

hid_dll.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
hid_dll.HidD_GetPreparsedData.restype = wt.BOOLEAN

hid_dll.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid_dll.HidD_FreePreparsedData.restype = wt.BOOLEAN

hid_dll.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
hid_dll.HidP_GetCaps.restype = wt.LONG

hid_dll.HidD_SetNumInputBuffers.argtypes = [wt.HANDLE, wt.ULONG]
hid_dll.HidD_SetNumInputBuffers.restype = wt.BOOLEAN

setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p

setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(GUID),
    wt.DWORD,
    ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
]
setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL

setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
    ctypes.c_void_p,
]
setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wt.BOOL

setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.restype = wt.BOOL

kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE
]
kernel32.CreateFileW.restype = wt.HANDLE

kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL

kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.CreateEventW.restype = wt.HANDLE

kernel32.ResetEvent.argtypes = [wt.HANDLE]
kernel32.ResetEvent.restype = wt.BOOL

kernel32.ReadFile.argtypes = [
    wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(OVERLAPPED)
]
kernel32.ReadFile.restype = wt.BOOL

kernel32.WriteFile.argtypes = [
    wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(OVERLAPPED)
]
kernel32.WriteFile.restype = wt.BOOL

kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD

kernel32.GetOverlappedResult.argtypes = [
    wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL
]
kernel32.GetOverlappedResult.restype = wt.BOOL

kernel32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED)]
kernel32.CancelIoEx.restype = wt.BOOL


@dataclass
class HidDeviceInfo:
    path: str
    vid: int
    pid: int
    release_number: int
    manufacturer: str
    product: str
    usb_serial: str
    input_report_len: int
    output_report_len: int
    firmware_version: str = ""
    hardware_sn: str = ""

    @property
    def display_name(self) -> str:
        spec = DEVICE_SPECS_BY_PID.get(self.pid)
        base = self.product or (spec.product_name if spec else f"WITRN {self.pid:#06x}")
        return base

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "vid": f"0x{self.vid:04X}",
            "pid": f"0x{self.pid:04X}",
            "release": f"0x{self.release_number:04X}",
            "manufacturer": self.manufacturer,
            "product": self.display_name,
            "usb_serial": self.usb_serial,
            "firmware_version": self.firmware_version,
            "hardware_sn": self.hardware_sn,
        }


def _read_hid_string(handle: int, fn) -> str:
    buf = ctypes.create_unicode_buffer(256)
    if fn(handle, buf, ctypes.sizeof(buf)):
        return buf.value.strip()
    return ""


def enumerate_witrn_devices(vid_filter: int = WITRN_VID) -> List[HidDeviceInfo]:
    """Enumerate all connected WITRN USB HID meters via Windows SetupAPI + HidD."""
    hid_guid = GUID()
    hid_dll.HidD_GetHidGuid(ctypes.byref(hid_guid))

    dev_info = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not dev_info or dev_info == INVALID_HANDLE_VALUE:
        return []

    results: List[HidDeviceInfo] = []
    # SP_DEVICE_INTERFACE_DETAIL_DATA_W cbSize is 8 on 64-bit Windows, 6 on 32-bit
    detail_cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6

    try:
        idx = 0
        while True:
            iface_data = SP_DEVICE_INTERFACE_DATA()
            iface_data.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                dev_info, None, ctypes.byref(hid_guid), idx, ctypes.byref(iface_data)
            ):
                break
            idx += 1

            req_size = wt.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                dev_info, ctypes.byref(iface_data), None, 0, ctypes.byref(req_size), None
            )
            if req_size.value <= 4:
                continue

            detail_buf = ctypes.create_string_buffer(req_size.value)
            ctypes.memmove(detail_buf, ctypes.byref(wt.DWORD(detail_cb_size)), 4)

            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                dev_info,
                ctypes.byref(iface_data),
                detail_buf,
                req_size.value,
                None,
                None,
            ):
                continue

            # DevicePath starts at byte offset 4 as UTF-16LE NUL-terminated string
            path = ctypes.wstring_at(ctypes.addressof(detail_buf) + 4)

            # Open with 0 desired access just to inspect VID/PID & strings without blocking active handles
            h = kernel32.CreateFileW(
                path,
                0,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                0,
                None,
            )
            if not h or h == INVALID_HANDLE_VALUE:
                continue

            try:
                attrs = HIDD_ATTRIBUTES()
                attrs.Size = ctypes.sizeof(HIDD_ATTRIBUTES)
                if not hid_dll.HidD_GetAttributes(h, ctypes.byref(attrs)):
                    continue
                if vid_filter and attrs.VendorID != vid_filter:
                    continue

                in_len, out_len = 65, 65
                ppd = ctypes.c_void_p()
                if hid_dll.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
                    try:
                        caps = HIDP_CAPS()
                        if hid_dll.HidP_GetCaps(ppd, ctypes.byref(caps)) == HIDP_STATUS_SUCCESS:
                            in_len = caps.InputReportByteLength or 65
                            out_len = caps.OutputReportByteLength or 65
                    finally:
                        hid_dll.HidD_FreePreparsedData(ppd)

                mfg = _read_hid_string(h, hid_dll.HidD_GetManufacturerString)
                prod = _read_hid_string(h, hid_dll.HidD_GetProductString)
                ser = _read_hid_string(h, hid_dll.HidD_GetSerialNumberString)

                results.append(
                    HidDeviceInfo(
                        path=path,
                        vid=attrs.VendorID,
                        pid=attrs.ProductID,
                        release_number=attrs.VersionNumber,
                        manufacturer=mfg,
                        product=prod,
                        usb_serial=ser,
                        input_report_len=in_len,
                        output_report_len=out_len,
                    )
                )
            finally:
                kernel32.CloseHandle(h)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(dev_info)

    # Prefer K2 first if multiple WITRN meters are attached
    results.sort(key=lambda d: (0 if d.pid == 0x5060 else 1, d.path))
    return results


class WinHidDevice:
    """Overlapped Windows HID device handle for reliable non-blocking reads and read-only queries."""

    def __init__(self, info: HidDeviceInfo):
        self.info = info
        self._handle: Optional[int] = None
        self._read_event: Optional[int] = None
        self._write_event: Optional[int] = None
        self._read_buf = ctypes.create_string_buffer(max(65, info.input_report_len))

    def open(self) -> None:
        if self._handle is not None:
            return
        h = kernel32.CreateFileW(
            self.info.path,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            None,
        )
        if not h or h == INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise OSError(err, f"Failed to open HID device (WinError {err}): {self.info.path}")

        # Increase Windows HID ring buffer to prevent dropped 100 Hz frames under load
        hid_dll.HidD_SetNumInputBuffers(h, 64)
        self._handle = h
        self._read_event = kernel32.CreateEventW(None, True, False, None)
        self._write_event = kernel32.CreateEventW(None, True, False, None)

    def close(self) -> None:
        if self._handle is not None:
            try:
                kernel32.CancelIoEx(self._handle, None)
            except Exception:
                pass
            kernel32.CloseHandle(self._handle)
            self._handle = None
        if self._read_event is not None:
            kernel32.CloseHandle(self._read_event)
            self._read_event = None
        if self._write_event is not None:
            kernel32.CloseHandle(self._write_event)
            self._write_event = None

    @property
    def is_open(self) -> bool:
        return self._handle is not None

    def read(self, timeout_ms: int = 100) -> Optional[bytes]:
        """Read one HID input report (returns 64-byte payload with Report ID 0 stripped, or None on timeout)."""
        if self._handle is None or self._read_event is None:
            raise OSError("HID device is not open")

        kernel32.ResetEvent(self._read_event)
        ov = OVERLAPPED()
        ov.hEvent = self._read_event
        bytes_read = wt.DWORD(0)
        read_len = self.info.input_report_len

        ok = kernel32.ReadFile(
            self._handle, self._read_buf, read_len, ctypes.byref(bytes_read), ctypes.byref(ov)
        )
        if not ok:
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise OSError(err, f"HID ReadFile failed (WinError {err})")
            wait = kernel32.WaitForSingleObject(self._read_event, timeout_ms)
            if wait == WAIT_TIMEOUT:
                kernel32.CancelIoEx(self._handle, ctypes.byref(ov))
                # Wait briefly for cancelled I/O completion so overlapped struct stays valid
                kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(bytes_read), True)
                return None
            if wait != WAIT_OBJECT_0:
                kernel32.CancelIoEx(self._handle, ctypes.byref(ov))
                raise OSError(f"HID WaitForSingleObject failed ({wait})")
            if not kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(bytes_read), False):
                err2 = ctypes.get_last_error()
                raise OSError(err2, f"HID GetOverlappedResult failed (WinError {err2})")

        n = bytes_read.value
        if n <= 0:
            return None
        raw = self._read_buf.raw[:n]
        # Strip leading Windows Report ID 0x00 if present
        if len(raw) == 65 and raw[0] == 0x00:
            return raw[1:]
        return raw

    def write(self, report: bytes, timeout_ms: int = 500) -> int:
        """Write one 65-byte HID output report (first byte must be Report ID 0x00)."""
        if self._handle is None or self._write_event is None:
            raise OSError("HID device is not open")

        out_len = max(65, self.info.output_report_len)
        padded = report[:out_len].ljust(out_len, b"\x00")
        kernel32.ResetEvent(self._write_event)
        ov = OVERLAPPED()
        ov.hEvent = self._write_event
        written = wt.DWORD(0)

        ok = kernel32.WriteFile(
            self._handle, padded, out_len, ctypes.byref(written), ctypes.byref(ov)
        )
        if not ok:
            err = ctypes.get_last_error()
            if err != ERROR_IO_PENDING:
                raise OSError(err, f"HID WriteFile failed (WinError {err})")
            wait = kernel32.WaitForSingleObject(self._write_event, timeout_ms)
            if wait != WAIT_OBJECT_0:
                kernel32.CancelIoEx(self._handle, ctypes.byref(ov))
                kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(written), True)
                raise TimeoutError("HID WriteFile timed out")
            if not kernel32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(written), False):
                err2 = ctypes.get_last_error()
                raise OSError(err2, f"HID WriteFile overlapped error (WinError {err2})")
        return written.value

    def query_read_only_memory(self, address: int, length: int, attempts: int = 15) -> Optional[bytes]:
        """Send a read-only 0x0A flash query and wait for the matching response frame."""
        cmd = build_flash_read_cmd(address, length)
        self.write(cmd)
        for _ in range(attempts):
            pkt = self.read(timeout_ms=150)
            if pkt is None:
                continue
            payload = parse_flash_read_response(pkt, length)
            if payload is not None:
                return payload
        return None

    def populate_metadata(self) -> None:
        """Read firmware version and hardware SN using strictly read-only 0x0A queries."""
        spec = DEVICE_SPECS_BY_PID.get(self.info.pid)
        if not spec:
            return
        try:
            fw_raw = self.query_read_only_memory(spec.fw_addr, 1)
            if fw_raw:
                self.info.firmware_version = decode_firmware_version(fw_raw)
        except Exception:
            pass
        try:
            sn_raw = self.query_read_only_memory(spec.sn_addr, 6)
            if sn_raw:
                self.info.hardware_sn = decode_sn_bytes(sn_raw)
        except Exception:
            pass

    def __enter__(self) -> "WinHidDevice":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
