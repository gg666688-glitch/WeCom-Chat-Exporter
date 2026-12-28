"""Read an explicitly copied native object. Private payloads stay in temp output by default."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import tempfile
import time

import win32clipboard as clipboard
from wecom_export.probe import process_path
from wecom_bulk.wire import clipboard_messages, fields, tree
from wecom_bulk.export import parse, export


DEFAULT_OUTPUT = Path(tempfile.gettempdir()) / 'wecom-exporter-probe'


def capture(label, output=DEFAULT_OUTPUT, account=None):
    clipboard.OpenClipboard()
    try:
        owner = clipboard.GetClipboardOwner()
        if not owner or Path(process_path(owner)).name.lower() != 'wxwork.exe':
            raise RuntimeError('Clipboard owner is not WXWork.exe')
        sequence = clipboard.GetClipboardSequenceNumber()
        formats, fmt = [], 0
        while True:
            fmt = clipboard.EnumClipboardFormats(fmt)
            if not fmt:
                break
            try:
                name = clipboard.GetClipboardFormatName(fmt)
            except Exception:
                name = str(fmt)
            formats.append(name)
        native = clipboard.RegisterClipboardFormat('WeWork Message')
        data = clipboard.GetClipboardData(native) if clipboard.IsClipboardFormatAvailable(native) else None
    finally:
        clipboard.CloseClipboard()
    report = {'formats': formats, 'sequence': sequence, 'native_available': isinstance(data, bytes)}
    folder = output / (time.strftime('%Y%m%d-%H%M%S') + '-' + label)
    folder.mkdir(parents=True, exist_ok=False)
    if isinstance(data, bytes):
        if len(data) > 64*1024*1024:
            raise ValueError('Native object too large')
        (folder / 'native.bin').write_bytes(data)
        rows = clipboard_messages(data)
        report.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), count=len(rows),
                      shapes=[[(f.number, f.wire, len(f.value) if isinstance(f.value, bytes) else f.value)
                               for f in fields(row)] for row in rows])
        (folder / 'private-tree.json').write_text(json.dumps([tree(row) for row in rows], ensure_ascii=False, indent=2), encoding='utf8')
        try:
            decoded = parse(data)
        except (ValueError, TypeError, UnicodeError, KeyError) as exc:
            report['structured_record_error'] = str(exc)
            if account is not None:
                raise ValueError('Copied object is not a structured record container') from exc
        else:
            outer = [m for m in decoded['messages'] if not m['parent_path']]
            report.update(decoded_nodes=len(decoded['messages']), outer_nodes=len(outer),
                          kinds=dict(Counter(m['kind'] for m in decoded['messages'])))
            if account is not None:
                account = Path(account).resolve(strict=True)
                if not (account / 'CacheMapping').is_dir():
                    raise ValueError('Explicit account directory must contain CacheMapping')
                result = export(folder / 'native.bin', account, output / 'exports', formal=True,
                                acquisition={'source': 'native_multiselect_research',
                                             'account_source': 'explicit_cli_account'})
                report.update(export_folder=result['folder'], outcome=result['outcome'],
                              counts=result['counts'], resources=result['resource_outcomes'])
    (folder / 'capture.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print(json.dumps({'folder': str(folder), **report}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('label')
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT, help='Output directory for private capture artifacts')
    parser.add_argument('--account', type=Path, help='Explicit verified account directory, enables proof export')
    args = parser.parse_args()
    capture(args.label, output=args.output, account=args.account)
