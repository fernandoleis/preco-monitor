"""Arquivos locais cifrados com DPAPI, vinculados ao usuário do Windows."""
import ctypes
import json
import os
import tempfile
import time
from pathlib import Path
from ctypes import wintypes


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def crypt(data, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('Este leitor local requer Windows (DPAPI).')
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    api = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        ok = api.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        ok = api.CryptProtectData(ctypes.byref(source), 'Preco Monitor', None, None, None, 1, ctypes.byref(target))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


def read(path, default=None):
    path = Path(path)
    return json.loads(crypt(path.read_bytes(), True).decode('utf-8')) if path.exists() else default


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = crypt(json.dumps(value, ensure_ascii=False).encode('utf-8'))
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem + '-', suffix='.tmp', delete=False) as handle:
        handle.write(encoded)
        temp = Path(handle.name)
    try:
        # Antivírus pode manter um handle transitório no arquivo recém-criado.
        for attempt in range(20):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.1)
    finally:
        temp.unlink(missing_ok=True)
