"""Small local-order dialog shared by all export sources."""
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk
from .orders import Orders


def show(app):
    if app.busy:
        app.note('请等待导出结束后管理资料。');return
    store=Orders(app.service.home)
    win=tk.Toplevel(app.root);win.title('资料与订单');win.geometry('650x430')
    frame=ttk.Frame(win,padding=20);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='将导出资料保存到订单',font=('Microsoft YaHei UI',15,'bold')).pack(anchor='w')
    ttk.Label(frame,text='默认只保存本地。发送后，资料由 Orca 当前配置的主理人及模型处理。',wraplength=590).pack(anchor='w',pady=10)
    title=tk.StringVar();choice=tk.StringVar();status=tk.StringVar(value='选择已有订单，或为新订单填写名称。')
    orders=store.list();items={'新建订单':None}
    items.update({f"{o['title']} · {o['id'][:8]}":o['id'] for o in orders})
    picker=ttk.Combobox(frame,textvariable=choice,values=list(items),state='readonly');picker.pack(fill='x');picker.current(0)
    ttk.Label(frame,text='新订单名称').pack(anchor='w',pady=(12,4))
    ttk.Entry(frame,textvariable=title).pack(fill='x')
    ttk.Label(frame,textvariable=status,wraplength=590).pack(fill='x',pady=14)
    actions=ttk.Frame(frame);actions.pack(fill='x')
    controls=[];events=queue.Queue();active=[False]

    def selected():return items[choice.get()]
    def process(send=False):
        if active[0]:return
        if not app.job or not app.job.get('result'):
            status.set('当前没有导出结果。请先导出聊天记录。');return
        ident=selected();new_title=title.get()
        if not ident and not new_title.strip():status.set('请输入新订单名称。');return
        source=app.job['result']['folder'];active[0]=True
        for c in controls:c.configure(state='disabled')
        status.set('正在保存资料…' if not send else '正在保存资料并提交至主理人…')
        def worker():
            try:
                order,batch=store.add(source,order_id=ident,title=new_title)
                if send:store.send(order['id'],batch['id'])
                events.put((order,None))
            except Exception as exc:events.put((None,str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def folder():
        ident=selected()
        if ident:os.startfile(store.root/ident)
        else:os.startfile(store.root)
    def sync():
        ident=selected()
        if not ident:status.set('请先选择已有订单。');return
        if active[0]:return
        active[0]=True;status.set('正在回读 Orca 条目绑定…')
        def worker():
            try:events.put((store.sync(ident),None))
            except Exception as exc:events.put((None,str(exc)))
        threading.Thread(target=worker,daemon=True).start()
    for text,command in [('仅保存本地',lambda:process()),('保存并发送至 Orca',lambda:process(True)),('打开订单目录',folder)]:
        b=ttk.Button(actions,text=text,command=command);b.pack(side='left',padx=(0,8));controls.append(b)
    ttk.Button(frame,text='同步 Orca 条目绑定',command=sync).pack(anchor='w',pady=(10,0))
    ttk.Label(frame,text='同一批资料不会重复追加。Orca 接受提交后会保存回执，完成状态由主理人确认。',wraplength=590).pack(anchor='w',pady=12)
    win.protocol('WM_DELETE_WINDOW',lambda:status.set('正在处理，请等待回执。') if active[0] else win.destroy())
    def poll():
        if not win.winfo_exists():return
        try:
            order,error=events.get_nowait();active[0]=False
            for c in controls:c.configure(state='normal')
            if error:status.set(error)
            else:
                key=f"{order['title']} · {order['id'][:8]}";items[key]=order['id'];picker.configure(values=list(items));choice.set(key)
                latest=store.load(order['id'])['batches'][-1]
                item=order.get('native_item')
                status.set(f"已绑定 Orca 条目 #{item['number']}，状态 {item['status']}" if item else
                           'Orca 已接受提交，订单和回执已保存，可稍后同步条目绑定。' if latest['delivery']=='accepted' else '资料已保存在本地订单。')
        except queue.Empty:pass
        win.after(100,poll)
    poll()
