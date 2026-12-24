"""已有账号文本导入的 CLI 与桌面进度适配。"""

import os
import uuid
from pathlib import Path

from ..accounts.existing_account_import import import_existing_accounts
from ..desktop.ipc import emit_event, emit_result
from ..kernel.sanitizer import account_reference
from ..proxy.routing import parse_lane_proxy_pool
from ..proxy.entry import parse_proxy, proxy_to_url
from .helpers import safe_print


def run_existing_account_import(args):
    try:
        text = Path(args.import_existing_accounts).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        emit_result(
            {"ok": False, "error": f"账号文件读取失败:{type(exc).__name__}", "results": []},
            enabled=bool(args.desktop_ipc),
        )
        raise SystemExit(3) from None
    network_mode = args.existing_account_network
    proxy = args.proxy
    proxy_pool = []
    if network_mode == "fixed":
        entry = parse_proxy(proxy) if args.proxy_explicit else None
        if entry is None:
            emit_result(
                {"ok": False, "error": "请填写有效的固定代理地址（主机和端口）。", "results": []},
                enabled=bool(args.desktop_ipc),
            )
            raise SystemExit(3)
        proxy = proxy_to_url(entry)
    elif network_mode == "direct":
        proxy = ""
        # 仅清理当前导入子进程的代理环境，避免旧版认证辅助请求再次继承代理。
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(name, None)
    else:
        proxy_pool = parse_lane_proxy_pool(args.proxy_pool)
    safe_print(f"[*] 已有账号导入网络方式：{network_mode}")
    batch_id = uuid.uuid4().hex

    def progress(item):
        detail = f"第 {item['line']} 行 · {item['stage']}"
        if item.get("error"):
            detail += f" · {item['error']}"
        emit_event(
            {
                "domain": "account_import",
                "operation": "existing_account_import",
                "batch_id": batch_id,
                "run_id": f"{batch_id}:{item['line']}",
                "account_ref": account_reference(item["email"]),
                "stage": item["stage"],
                "status": item["status"],
                "detail": detail,
                "account_terminal": item["status"] != "running",
            }
        )

    result = import_existing_accounts(
        text,
        workers=args.workers,
        proxy=proxy,
        proxy_pool=proxy_pool,
        network_mode=network_mode,
        timeout=max(30, args.refresh_timeout),
        progress=progress,
    )
    emit_result(result, enabled=bool(args.desktop_ipc))
    if not result["ok"]:
        raise SystemExit(3)
