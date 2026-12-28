"""Bounded native hotkey check. Supply an observed message point in the current window."""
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
    parser.add_argument('--hwnd',type=int,required=True)
    parser.add_argument('--x',type=int,required=True)
    parser.add_argument('--y',type=int,required=True)
    parser.add_argument('--end-x',type=int,required=True)
    parser.add_argument('--end-y',type=int,required=True)
    parser.add_argument('--expected',type=int,required=True)
    parser.add_argument('--account',type=Path,required=True)
    parser.add_argument('--home',type=Path,default=Path(tempfile.gettempdir())/'wecom-exporter-smoke-ordinary')
    args=parser.parse_args()
    home=args.home
    service=Service(home);service.settings['ordinary_account']=str(args.account)
    root=tk.Tk();app=Application(root,service,auto_open=True)
    # A previous diagnostic result must not satisfy this run.
    app.job=None;app.update_summary()
    stage=['ready'];deadline=time.monotonic()+30;report={}
    def tick():
        try:
            if time.monotonic()>deadline:raise RuntimeError('timeout '+stage[0]+' '+app.status.get())
            if stage[0]=='ready' and app.hotkeys_ready:
                w=Desktop(backend='win32').window(handle=args.hwnd);w.restore();w.move_window(x=50,y=20);w.set_focus();time.sleep(.3)
                rect=w.rectangle();mouse.move(coords=(rect.left+args.x,rect.top+args.y))
                keyboard.send_keys('^%{F8}');stage[0]='start'
            elif stage[0]=='start' and app.range_state and not app.busy:
                report['start_hotkey']=True
                w=Desktop(backend='win32').window(handle=args.hwnd);rect=w.rectangle();mouse.move(coords=(rect.left+args.end_x,rect.top+args.end_y))
                keyboard.send_keys('^%{F9}');stage[0]='finish'
            elif stage[0]=='finish' and not app.busy and app.job and app.job.get('result'):
                result=app.job['result']
                assert result['counts']['messages']==args.expected, result['counts']
                report.update(finish_hotkey=True,outcome=result['outcome'],counts=result['counts'],account_correct=app.job['account']==str(args.account))
                root.update()
                report['automatic_save_window']=any(w.winfo_class()=='Toplevel' and w.title()=='导出结果与保存' for w in root.winfo_children())
                assert report['automatic_save_window']
                root.attributes('-topmost',True);root.update()
                from PIL import ImageGrab
                ImageGrab.grab(window=root.winfo_id()).save(str(home/'ui.png'))
                (home/'result.json').write_text(json.dumps(report,indent=2),encoding='utf8')
                print(report,flush=True);app.close();return
        except Exception as exc:
            report['error']=repr(exc);print('FAILED',repr(exc),flush=True);app.close();return
        root.after(60,tick)
    root.after(100,tick);root.mainloop()
    if report.get('error'):raise SystemExit(1)


if __name__=='__main__':main()
