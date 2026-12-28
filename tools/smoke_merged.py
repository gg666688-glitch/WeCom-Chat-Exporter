"""One actual Ctrl+Alt+E run on an explicitly observed native card."""
import argparse
import ctypes
ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
from pywinauto import Desktop, mouse, keyboard
from wecom_bulk.app import Application
from wecom_bulk.service import Service


def main():
    parser=argparse.ArgumentParser()
    for name in ('hwnd','x','y','expected'):parser.add_argument('--'+name,type=int,required=True)
    parser.add_argument('--home',type=Path,default=Path(tempfile.gettempdir())/'wecom-exporter-smoke-merged')
    args=parser.parse_args()
    home=args.home
    root=tk.Tk();app=Application(root,Service(home),auto_open=True);app.job=None
    stage=['ready'];deadline=time.monotonic()+30;result={}
    def tick():
        try:
            if time.monotonic()>deadline:raise RuntimeError(stage[0]+' '+app.status.get())
            if stage[0]=='ready' and app.hotkeys_ready:
                w=Desktop(backend='win32').window(handle=args.hwnd);w.restore();w.set_focus();rect=w.rectangle()
                mouse.move(coords=(rect.left+args.x,rect.top+args.y));keyboard.send_keys('^%e');stage[0]='export'
            elif stage[0]=='export' and app.job and app.job.get('result') and not app.busy:
                r=app.job['result'];assert r['counts']['messages']==(args.expected or app.job['entries']),r['counts']
                result.update(counts=r['counts'],outcome=r['outcome'],source=app.job['acquisition'])
                result['automatic_save_window']=any(w.winfo_class()=='Toplevel' and w.title()=='导出结果与保存' for w in root.winfo_children())
                assert result['automatic_save_window']
                (home/('result-'+str(r['counts']['messages'])+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
                print(result,flush=True);app.close();return
        except Exception as exc:result['error']=str(exc);print(result,flush=True);app.close();return
        root.after(60,tick)
    root.after(100,tick);root.mainloop()
    if result.get('error'):raise SystemExit(1)


if __name__=='__main__':main()
