"""Modern Windows IFileOpenDialog folder picker on its own STA thread."""
import ctypes as c
from ctypes import wintypes as w
import queue
import threading
import tkinter as tk
import uuid


class GUID(c.Structure):
    _fields_=[('a',w.DWORD),('b',w.WORD),('d',w.WORD),('e',c.c_ubyte*8)]
    @classmethod
    def of(cls,text):return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


def method(pointer,index,*types):
    address=c.cast(pointer,c.POINTER(c.POINTER(c.c_void_p))).contents[index]
    return c.WINFUNCTYPE(c.c_long,c.c_void_p,*types)(address)


def choose_folder(owner,title,initial=None):
    ole=c.WinDLL('ole32');shell=c.WinDLL('shell32')
    ole.CoInitializeEx.argtypes=[c.c_void_p,w.DWORD]
    ole.CoCreateInstance.argtypes=[c.POINTER(GUID),c.c_void_p,w.DWORD,c.POINTER(GUID),c.POINTER(c.c_void_p)]
    ole.CoTaskMemFree.argtypes=[c.c_void_p]
    dialog=c.c_void_p();item=c.c_void_p();initial_item=c.c_void_p()
    initialized=ole.CoInitializeEx(None,2)>=0
    def checked(hr):
        if hr<0:raise OSError(f'Windows 文件夹选择器错误 0x{hr&0xffffffff:08X}')
    try:
        checked(ole.CoCreateInstance(c.byref(GUID.of('DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7')),None,1,
                  c.byref(GUID.of('D57C7288-D4AD-4768-BE02-9D969532D960')),c.byref(dialog)))
        checked(method(dialog,9,w.DWORD)(dialog,0x868))
        checked(method(dialog,17,w.LPCWSTR)(dialog,title))
        checked(method(dialog,18,w.LPCWSTR)(dialog,'选择文件夹'))
        if initial:
            shell.SHCreateItemFromParsingName.argtypes=[w.LPCWSTR,c.c_void_p,c.POINTER(GUID),c.POINTER(c.c_void_p)]
            if shell.SHCreateItemFromParsingName(str(initial),None,c.byref(GUID.of('43826D1E-E718-42EE-BC55-A1E261C37BFE')),c.byref(initial_item))>=0:
                checked(method(dialog,12,c.c_void_p)(dialog,initial_item))
        hr=method(dialog,3,w.HWND)(dialog,owner)
        if hr&0xffffffff==0x800704C7:return ''
        checked(hr)
        checked(method(dialog,20,c.POINTER(c.c_void_p))(dialog,c.byref(item)))
        text=c.c_void_p()
        checked(method(item,5,w.DWORD,c.POINTER(c.c_void_p))(item,0x80058000,c.byref(text)))
        try:return c.wstring_at(text)
        finally:ole.CoTaskMemFree(text)
    finally:
        for pointer in (item,initial_item,dialog):
            if pointer.value:method(pointer,2)(pointer)
        if initialized:ole.CoUninitialize()


def ask_directory(parent,title,initial=None):
    parent.update_idletasks()
    import win32gui
    owner=win32gui.GetAncestor(parent.winfo_id(),2)
    result=queue.Queue();done=tk.BooleanVar(parent,value=False);answer=[]
    after_id=[None]
    def worker():
        try:result.put((choose_folder(owner,title,initial),None))
        except Exception as exc:result.put(('',exc))
    def poll():
        after_id[0]=None
        try:
            if not parent.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            answer.extend(result.get_nowait())
            done.set(True)
        except queue.Empty:
            try:
                if parent.winfo_exists():
                    after_id[0]=parent.after(50,poll)
            except tk.TclError:
                pass
    threading.Thread(target=worker,daemon=True).start()
    after_id[0]=parent.after(50,poll)
    try:
        parent.wait_variable(done)
    except tk.TclError:
        return ''
    finally:
        if after_id[0] is not None:
            try:
                if parent.winfo_exists():
                    parent.after_cancel(after_id[0])
            except tk.TclError:
                pass
    if len(answer)<2:
        return ''
    if answer[1]:raise answer[1]
    return answer[0]
