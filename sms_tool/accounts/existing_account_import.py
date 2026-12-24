"""通过账号、密码和 TOTP 密钥批量登录 OAuth，验证 AT 后保存账号。"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor

from pyotp.totp import TOTP

from ..kernel.sanitizer import account_reference, sanitize_text
from ..registration.cancel import RegistrationCancelled, cancel_scope, ensure_not_cancelled

logger = logging.getLogger(__name__)


def parse_account_lines(text):
    accounts = []
    rejected = []
    seen = set()
    for number, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        if not raw.strip():
            continue
        parts = raw.split("----")
        if len(parts) != 3:
            rejected.append(
                {"line": number, "email": "", "ok": False, "error": "格式错误，应为：账号----密码----2FA密钥"}
            )
            continue
        email, password, secret = (part.strip() for part in parts)
        email = email.lower()
        secret = "".join(secret.split()).upper()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or not password or not secret:
            rejected.append({"line": number, "email": "", "ok": False, "error": "邮箱、密码或2FA密钥缺失或格式无效"})
            continue
        try:
            TOTP(secret).now()
        except (ValueError, TypeError):
            rejected.append(
                {"line": number, "email": email, "ok": False, "error": "2FA密钥无效，请填写长期密钥而非六位验证码"}
            )
            continue
        if email in seen:
            rejected.append(
                {
                    "line": number,
                    "email": email,
                    "ok": False,
                    "skipped": True,
                    "error": "邮箱重复，已保留首次出现的账号",
                }
            )
            continue
        seen.add(email)
        accounts.append({"line": number, "email": email, "password": password, "totp_secret": secret})
    return accounts, rejected


def _import_one(account, *, proxy, network_mode, timeout, progress):
    from .account_identity import resolve_account_proxy
    from .account_recovery import _verify_and_persist_candidate
    from ..codex.oauth import _save_oauth_tokens, collect_codex_oauth_tokens
    from ..config import CFG
    from ..session.converter import parse_jwt_payload
    from ..session.refresh import load_seed_session, new_session_path

    email = account["email"]
    stage = "oauth"

    def report(status="running", error=""):
        item = {
            "line": account["line"],
            "email": email,
            "stage": stage,
            "ok": status == "success",
            "status": status,
        }
        if error:
            for secret in (account["password"], account["totp_secret"]):
                error = error.replace(secret, "[REDACTED]")
            item["error"] = sanitize_text(error)[:240]
        if progress is not None:
            progress(item)
        return item

    try:
        ensure_not_cancelled()
        data, json_path = load_seed_session(email=email)
        data.update(
            {
                "email": email,
                "password": account["password"],
                "totp_secret": account["totp_secret"],
                "registration_mode": "password",
                "import_source": "password_totp",
            }
        )
        selected_proxy = (
            resolve_account_proxy(data, fallback_proxy=proxy, config=CFG) if network_mode == "pool" else proxy or ""
        )
        report()
        result = collect_codex_oauth_tokens(
            data,
            proxy=selected_proxy,
            timeout=timeout,
            force_email_otp_login=False,
            phone_probe_only=True,
            password_only=True,
        )
        ensure_not_cancelled()
        if not result["ok"]:
            return report("failed", str(result.get("error") or "OAuth 登录失败"))
        tokens = result["tokens"]
        token_email = str(parse_jwt_payload(tokens.get("id_token", "")).get("email") or "").strip().lower()
        if token_email != email:
            return report("failed", "OAuth 返回的账号身份与导入邮箱不一致")
        stage = "verify"
        report()
        candidate = {
            **data,
            "access_token": tokens["access_token"],
            "id_token": tokens.get("id_token", ""),
            "oauth_refresh_token": tokens["refresh_token"],
            "registration_mode": "password",
            "import_source": "password_totp",
        }
        verification = _verify_and_persist_candidate(
            data,
            candidate,
            mode="password_totp_oauth",
            proxy=selected_proxy,
            timeout=min(timeout, 60),
            persist=False,
            proxy_override=True,
        )
        if not verification["ok"]:
            return report("failed", str(verification["error"]))
        ensure_not_cancelled()
        stage = "save"
        report()
        verified = verification["_verified_data"]
        saved = _save_oauth_tokens(
            verified, json_path or new_session_path(verified), tokens, email, "password_totp_oauth", result=result
        )
        if not saved["persisted"]:
            return report("failed", str(saved["persistence"]["error_code"]))
        stage = "completed"
        return report("success")
    except RegistrationCancelled:
        item = report("cancelled", "已取消")
        item["skipped"] = True
        return item
    except Exception as exc:
        # 每个账号是独立的外部登录事务；异常不应丢掉其他账号的结果，也不输出凭据。
        logger.error(
            "existing account import failed: account=%s stage=%s type=%s",
            account_reference(email),
            stage,
            type(exc).__name__,
        )
        return report("failed", f"{stage}:{type(exc).__name__}")


def import_existing_accounts(
    text, *, workers=4, proxy=None, proxy_pool=None, network_mode="pool", timeout=300, progress=None
):
    accounts, results = parse_account_lines(text)
    if not accounts and not results:
        return {
            "ok": False,
            "total": 0,
            "success": 0,
            "failed": 0,
            "skipped": 0,
            "error": "未提供账号",
            "results": [],
        }
    proxies = [""] if network_mode == "direct" else [proxy] if network_mode == "fixed" else proxy_pool or [proxy]
    with cancel_scope():
        with ThreadPoolExecutor(max_workers=max(1, min(int(workers), 16))) as executor:
            futures = [
                executor.submit(
                    _import_one,
                    account,
                    proxy=proxies[index % len(proxies)],
                    network_mode=network_mode,
                    timeout=timeout,
                    progress=progress,
                )
                for index, account in enumerate(accounts)
            ]
            results.extend(future.result() for future in futures)
    results.sort(key=lambda item: item["line"])
    success = sum(item["ok"] for item in results)
    skipped = sum(bool(item.get("skipped")) for item in results)
    failed = len(results) - success - skipped
    return {
        "ok": failed == 0 and not any(item.get("status") == "cancelled" for item in results),
        "total": len(results),
        "success": success,
        "failed": failed,
        "skipped": skipped,
        "results": results,
    }
