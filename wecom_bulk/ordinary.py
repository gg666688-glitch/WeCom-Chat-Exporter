"""Native contiguous selection, with OCR restricted to native command labels."""
import ctypes
import time
import win32api
import win32clipboard as clipboard
import win32gui as gui
import win32process
from pywinauto import Desktop, mouse, keyboard
from .acquire import AcquisitionError, ClipboardBackup, _menu_click_point, compact, read_card, wait_modifiers_released


def _window_scale(hwnd) -> float:
    try:
        raw = ctypes.windll.user32.GetDpiForWindow(hwnd) if gui.IsWindow(hwnd) else 96
        return (raw / 96) if raw and raw > 0 else 1.0
    except Exception:
        return 1.0


def window(hwnd):
    if not gui.IsWindow(hwnd) or gui.IsIconic(hwnd) or gui.GetForegroundWindow() != hwnd:
        raise AcquisitionError('请保持原企业微信会话在前台。')
    return Desktop(backend='win32').window(handle=hwnd).wrapper_object()


def released():
    wait_modifiers_released(retries=150)


def header(picture, scale: float = 1.0):
    top_h = min(picture.height, max(40, round(65 * scale)))
    right_cut = min(picture.width - 1, max(round(picture.width * .30) + 10, picture.width - round(100 * scale)))
    return picture.crop((round(picture.width * .30), 0, right_cut, top_h)).tobytes()


def begin(target, ocr):
    released()
    hwnd, point = target['hwnd'], target['point']
    root = window(hwnd)
    scale = _window_scale(hwnd)
    rect = tuple(gui.GetWindowRect(hwnd))
    jitter = max(8, round(8 * scale))
    if rect!=tuple(target['rect']) or max(abs(a-b) for a,b in zip(point,win32api.GetCursorPos()))>jitter:
        raise AcquisitionError('窗口或鼠标已移动，请重新标记起点。')
    x,y=point[0]-rect[0],point[1]-rect[1]
    min_w = round(680 * scale)
    top_margin = round(68 * scale)
    if not rect[2]-rect[0] > min_w or not .30*(rect[2]-rect[0]) < x < rect[2]-rect[0]-15 or not top_margin < y < (rect[3]-rect[1])*.70:
        raise AcquisitionError('请悬停在会话中完整可见的起始消息上。')
    state={'hwnd':hwnd,'rect':rect,'scale':scale,'header':header(root.capture_as_image(), scale),'at':time.monotonic()}
    mouse.click(button='right',coords=point)
    menus=[]
    pid=win32process.GetWindowThreadProcessId(hwnd)[1]
    for _ in range(20):
        menus=[]
        def _visit(h, _):
            try:
                if (gui.IsWindowVisible(h) and gui.GetClassName(h)=='DuiMenuWnd'
                        and win32process.GetWindowThreadProcessId(h)[1]==pid):
                    owner = gui.GetWindow(h, 4)
                    if owner in (hwnd, 0) or gui.GetAncestor(owner, 2) == hwnd:
                        menus.append(h)
            except Exception:
                return
        gui.EnumWindows(_visit, None)
        if len(menus)==1:break
        time.sleep(.05)
    if len(menus)!=1:
        raise AcquisitionError('未确认原生消息菜单。')
    menu=menus[0]
    try:
        menu_root=Desktop(backend='win32').window(handle=menu)
        picture=menu_root.capture_as_image()
        for _ in range(16):
            time.sleep(.06)
            current=menu_root.capture_as_image()
            if current.size==picture.size and current.tobytes()==picture.tobytes():break
            picture=current
        else:
            raise AcquisitionError('菜单未稳定，请重试。')
        left=min(round(32*scale), max(0, picture.width // 3))
        rows=ocr.read(picture.crop((left,0,max(left+16, picture.width-8),picture.height)),scale=4)
        for row_item in rows:
            row_item['x'] += left
            row_item['right'] += left
        matches=[r for r in rows if compact(r['text'])=='多选']
        if len(matches)!=1:
            raise AcquisitionError('当前消息菜单没有唯一的多选命令。')
        r=matches[0]
        pt=_menu_click_point(gui.GetWindowRect(menu), picture.size, r)
        if gui.GetAncestor(gui.WindowFromPoint(pt),2)!=menu:
            raise AcquisitionError('菜单位置已变化。')
        mouse.click(coords=pt)
    finally:
        try:
            if gui.IsWindow(menu) and gui.IsWindowVisible(menu):gui.PostMessage(menu,16,0,0)
        except Exception:
            pass
    time.sleep(.15)
    verified=root.capture_as_image()
    if not selection_mode(verified,ocr) or len(selected_rows(verified, scale=scale))!=1:
        raise AcquisitionError('未能确认唯一的起点已被选中，请关闭客户端多选后重新标记。')
    return state


def selected_rows(picture, scale: float = 1.0):
    """Native blue checkboxes, never message text. Validated Chinese light layout."""
    scale = scale if scale and scale > 0 else 1.0
    p=picture.convert('RGB');x=round(p.width*.316)
    x_start = max(0, x - round(8 * scale))
    x_end = max(x_start + 3, x - round(5 * scale))
    y_start = min(p.height, round(64 * scale))
    y_end = round(p.height*.84)
    min_h = max(8, round(10 * scale))
    max_h = max(min_h + 6, round(32 * scale))
    bands=[];start=None
    for y in range(y_start, y_end):
        blue=sum(1 for xx in range(x_start, min(p.width, x_end)) if (lambda c:c[0]<100 and 100<c[1]<190 and c[2]>190)(p.getpixel((xx,y))))>=2
        if blue and start is None:start=y
        if not blue and start is not None:
            if min_h<=y-start<=max_h:bands.append((start+y)//2)
            start=None
    return bands


def selection_mode(picture,ocr):
    # Only the native selection toolbar is read, below the message area.
    # A group sidebar narrows the toolbar. Include its first command;
    # the second crop keeps legacy OCR grouping for the remaining labels.
    labels=''
    for left in (.30,.38):
        crop=picture.crop((round(picture.width*left),round(picture.height*.85),round(picture.width*.84),round(picture.height*.96)))
        labels+=''.join(compact(r['text']) for r in ocr.read(crop,scale=3))
        if '逐条转发' in labels and '删除' in labels and ('另存为' in labels or '合并转发' in labels):return True
    return False



def finish(state, target, ocr):
    released()
    hwnd=state['hwnd'];root=window(hwnd)
    scale=state.get('scale') or _window_scale(hwnd)
    if target['hwnd']!=hwnd or time.monotonic()-state['at']>300 or tuple(gui.GetWindowRect(hwnd))!=state['rect']:
        raise AcquisitionError('范围选择已过期、会话窗口改变或窗口移动，请重新标记起点。')
    point=target['point'];a,b,c,d=state['rect']
    if not .33*(c-a)<point[0]-a<c-a-15 or not round(68*scale)<point[1]-b<(d-b)*.84:
        raise AcquisitionError('请悬停在消息气泡内标记终点，避开工具栏。')
    picture=root.capture_as_image()
    if header(picture, scale)!=state['header']:
        raise AcquisitionError('会话标题区域已变化，请重新标记起点。')
    if not selection_mode(picture,ocr):
        raise AcquisitionError('企业微信已退出多选。请重新悬停起始消息并按 Ctrl+Alt+F8。')
    window(hwnd)
    jitter = max(8, round(8 * scale))
    if max(abs(a-b) for a,b in zip(point,win32api.GetCursorPos()))>jitter:
        raise AcquisitionError('终点识别期间鼠标移动，请保持在末条消息上重试 F9。')
    backup=ClipboardBackup();before=backup.mark()
    try:
        if header(root.capture_as_image(), scale)!=state['header']:
            raise AcquisitionError('会话在识别期间变化，已停止复制。')
        # Native Shift selection keeps the original anchor across scrolling.
        keyboard.send_keys('{VK_SHIFT down}')
        try:mouse.click(coords=point)
        finally:keyboard.send_keys('{VK_SHIFT up}')
        time.sleep(.15)
        window(hwnd)
        selected=selected_rows(root.capture_as_image(), scale=scale)
        if not selected:
            raise AcquisitionError('未检测到已选消息，请重新标记起点。')
        keyboard.send_keys('^c')
        deadline=time.monotonic()+2
        while clipboard.GetClipboardSequenceNumber()==before and time.monotonic()<deadline:time.sleep(.025)
        after=clipboard.GetClipboardSequenceNumber()
        if after==before:raise AcquisitionError('未取得新的批量记录。客户端可能已退出多选，请重新标记起点。')
        backup.last_sequence=after
        data,parsed,seq=read_card(after)
        return data,parsed,{'source':'ordinary_native_shift_endpoint','clipboard_sequence':seq,
                            'coverage':'native_exact_anchor_to_hovered_endpoint','visible_selected_rows':len(selected)}
    finally:
        try:
            backup.restore()
        except Exception:
            pass
