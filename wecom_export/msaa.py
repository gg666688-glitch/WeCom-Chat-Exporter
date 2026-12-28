"""Read-only Microsoft Active Accessibility probe."""
import ctypes
from ctypes import wintypes

import comtypes
import comtypes.client
from comtypes.automation import VARIANT


def inspect(hwnd: int, limit=2000):
    interface = comtypes.client.GetModule("oleacc.dll").IAccessible
    dll = ctypes.OleDLL("oleacc")
    get = dll.AccessibleObjectFromWindow
    get.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.POINTER(comtypes.GUID), ctypes.POINTER(ctypes.POINTER(interface))]
    get.restype = ctypes.HRESULT
    children = dll.AccessibleChildren
    children.argtypes = [ctypes.POINTER(interface), ctypes.c_long, ctypes.c_long,
                        ctypes.POINTER(VARIANT), ctypes.POINTER(ctypes.c_long)]
    children.restype = ctypes.HRESULT
    root = ctypes.POINTER(interface)()
    get(hwnd, 0xFFFFFFFC, ctypes.byref(interface._iid_), ctypes.byref(root))
    queue, result, errors = [(root, 0, 0)], [], []
    while queue and len(result) < limit:
        obj, child_id, depth = queue.pop(0)
        row = {"depth": depth, "child_id": child_id}
        for key in ("Name", "Value", "Description", "Role", "State", "DefaultAction"):
            try:
                row[key.lower()] = getattr(obj, "acc" + key)[child_id]
            except Exception:
                pass
        result.append(row)
        if child_id or depth >= 20:
            continue
        try:
            count = min(int(obj.accChildCount), limit - len(result))
            if count <= 0:
                continue
            values = (VARIANT * count)()
            obtained = ctypes.c_long()
            children(obj, 0, count, values, ctypes.byref(obtained))
            for i in range(obtained.value):
                value = values[i].value
                if isinstance(value, int):
                    queue.append((obj, value, depth + 1))
                else:
                    queue.append((value.QueryInterface(interface), 0, depth + 1))
        except Exception as exc:
            errors.append(str(exc))
    return {"nodes": result, "errors": errors, "truncated": bool(queue)}
