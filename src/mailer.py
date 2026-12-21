import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html import escape
from typing import Optional

import config
from src.reporter import InitialLoadAssessment


def _sign_hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _get_signature_key(secret_key: str, date_stamp: str, region: str, service: str) -> bytes:
    k_date = _sign_hmac(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sign_hmac(k_date, region)
    k_service = _sign_hmac(k_region, service)
    return _sign_hmac(k_service, "aws4_request")


def is_email_configured() -> bool:
    return bool(
        config.AWS_ACCESS_KEY_ID
        and config.AWS_SECRET_ACCESS_KEY
        and config.EMAIL_FROM
        and config.REPORT_EMAIL_TO
    )


def send_ses_email(
    subject: str,
    text_body: str,
    html_body: str,
    to_addresses: Optional[list[str]] = None,
) -> dict:
    """
    Send an email via Amazon SES v2 API using AWS Signature Version 4 (stdlib only).
    """
    if not config.AWS_ACCESS_KEY_ID or not config.AWS_SECRET_ACCESS_KEY:
        raise RuntimeError("AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY não configurados.")
    if not config.EMAIL_FROM:
        raise RuntimeError("EMAIL_FROM não configurado.")

    recipients = to_addresses or [
        addr.strip() for addr in config.REPORT_EMAIL_TO.split(",") if addr.strip()
    ]
    if not recipients:
        raise RuntimeError("REPORT_EMAIL_TO não configurado.")

    region = config.AWS_SES_REGION or "sa-east-1"
    host = f"email.{region}.amazonaws.com"
    canonical_uri = "/v2/email/outbound-emails"
    endpoint = f"https://{host}{canonical_uri}"

    payload_bytes = json.dumps(
        {
            "FromEmailAddress": config.EMAIL_FROM,
            "Destination": {"ToAddresses": recipients},
            "Content": {
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {
                        "Text": {"Data": text_body, "Charset": "UTF-8"},
                        "Html": {"Data": html_body, "Charset": "UTF-8"},
                    },
                }
            },
        }
    ).encode("utf-8")

    now_utc = datetime.now(timezone.utc)
    amz_date = now_utc.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now_utc.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload_bytes).hexdigest()

    canonical_headers = (
        f"content-type:application/json\n"
        f"host:{host}\n"
        f"x-amz-date:{amz_date}\n"
    )
    signed_headers = "content-type;host;x-amz-date"
    canonical_request = (
        f"POST\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )

    credential_scope = f"{date_stamp}/{region}/ses/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )

    signing_key = _get_signature_key(config.AWS_SECRET_ACCESS_KEY, date_stamp, region, "ses")
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"AWS4-HMAC-SHA256 Credential={config.AWS_ACCESS_KEY_ID}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    req = urllib.request.Request(
        endpoint,
        data=payload_bytes,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Host": host,
            "X-Amz-Date": amz_date,
            "Authorization": authorization,
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {"status": resp.status}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Erro Amazon SES HTTP {exc.code}: {err_body}") from exc


def build_daily_report_email(
    assessment: InitialLoadAssessment,
    mode: str,
    final_status: str,
    total_discovered: int,
    pending_new_count: int,
    pending_updated_count: int,
    downloaded_count: int,
    changes: list[dict],
    run_failures: list[dict],
    is_test: bool = False,
) -> tuple[str, str, str]:
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    today_br = datetime.now().strftime("%d/%m/%Y")
    prefix = "[TESTE] " if is_test else ""
    bot_name = f"bot-ricms-{config.BOT_UF.lower()}"
    report_title = f"{bot_name} - Relatório de {today_br}"
    subject = f"{prefix}{report_title}"

    status_badge_color = "#dc2626" if run_failures else ("#2563eb" if changes else "#059669")
    status_label = (
        "Com falhas" if run_failures else ("Alterações detectadas" if changes else "Sem alterações")
    )
    if is_test:
        status_label = "E-mail de Teste"

    text_lines = [
        report_title,
        f"Data/Hora: {now_str}",
        f"Modo: {mode} | Status: {final_status}",
        "",
    ]
    if mode == "init":
        text_lines.append(f"Carga Inicial: {assessment.summary_text}")
    text_lines.extend([
        f"URLs descobertas: {total_discovered}",
        f"Novas pendentes: {pending_new_count} | Alteradas pendentes: {pending_updated_count}",
        f"Baixadas com êxito: {downloaded_count} | Falhas: {len(run_failures)}",
        "",
    ])

    changes_html = ""
    if changes:
        items_html = []
        text_lines.append("Adições:")
        for item in changes:
            if item["type"] == "updated":
                desc = f"Atualizada — Data da norma: {item['norm_date']} ({item['date_source']})"
                items_html.append(
                    f"<li><strong>{escape(item['url'])}</strong><br>"
                    f"<span style='color:#4b5563;font-size:13px;'>{escape(desc)}<br>"
                    f"PDF: <code>{escape(item['pdf_path'])}</code></span></li>"
                )
            else:
                desc = "Nova norma incorporada"
                items_html.append(
                    f"<li><strong>{escape(item['url'])}</strong><br>"
                    f"<span style='color:#4b5563;font-size:13px;'>{escape(desc)}<br>"
                    f"PDF: <code>{escape(item['pdf_path'])}</code></span></li>"
                )
            text_lines.append(f"- {item['url']} ({desc}) -> {item['pdf_path']}")
        changes_html = (
            "<h3 style='margin-top:20px;margin-bottom:8px;'>Adições</h3>"
            f"<ul style='padding-left:18px;line-height:1.5;'>{''.join(items_html)}</ul>"
        )
        text_lines.append("")

    failures_html = ""
    if run_failures:
        f_items = []
        text_lines.append("Falhas registradas:")
        for f in run_failures:
            f_items.append(
                f"<li><strong>{escape(f['url'])}</strong>: {escape(f['reason'])}</li>"
            )
            text_lines.append(f"- {f['url']}: {f['reason']}")
        failures_html = (
            "<h3 style='margin-top:20px;color:#b91c1c;'>Falhas</h3>"
            f"<ul style='padding-left:18px;color:#b91c1c;'>{''.join(f_items)}</ul>"
        )

    initial_load_row = ""
    if mode == "init":
        initial_load_row = f"""
        <tr>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;width:210px;"><strong>Carga Inicial</strong></td>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;">{escape(assessment.summary_text)}</td>
        </tr>"""

    html_body = f"""
    <div style="font-family:system-ui,-apple-system,sans-serif;max-width:760px;margin:0 auto;color:#111827;">
      <div style="border-bottom:2px solid #e5e7eb;padding-bottom:12px;margin-bottom:16px;">
        <h2 style="margin:0 0 6px 0;">{escape(report_title)}</h2>
        <span style="display:inline-block;background:{status_badge_color};color:#fff;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;">
          {escape(status_label)}
        </span>
        <span style="color:#6b7280;font-size:13px;margin-left:8px;">{escape(now_str)}</span>
      </div>

      <table style="width:100%;border-collapse:collapse;font-size:14px;margin-bottom:16px;">{initial_load_row}
        <tr>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;width:210px;"><strong>URLs monitoradas</strong></td>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;">{total_discovered}</td>
        </tr>
        <tr>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;"><strong>Novas / Alteradas</strong></td>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;">{pending_new_count} nova(s), {pending_updated_count} alterada(s)</td>
        </tr>
        <tr>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;"><strong>Baixadas com êxito</strong></td>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;">{downloaded_count} (Falhas: {len(run_failures)})</td>
        </tr>
      </table>

      {changes_html}
      {failures_html}

      <p style="color:#6b7280;font-size:12px;margin-top:24px;border-top:1px solid #e5e7eb;padding-top:12px;">
        Enviado automaticamente pelo container <code>{escape(bot_name)}</code> na VPS 177.153.193.150 via Amazon SES ({escape(config.AWS_SES_REGION)}).
      </p>
    </div>
    """

    return subject, "\n".join(text_lines), html_body


def send_daily_report_email(
    logger: logging.Logger,
    assessment: InitialLoadAssessment,
    mode: str,
    final_status: str,
    total_discovered: int,
    pending_new_count: int,
    pending_updated_count: int,
    downloaded_count: int,
    changes: list[dict],
    run_failures: list[dict],
    is_test: bool = False,
) -> bool:
    if not is_email_configured():
        logger.warning("Envio de e-mail ignorado: variáveis AWS SES / EMAIL_FROM / REPORT_EMAIL_TO não configuradas.")
        return False

    subject, text_body, html_body = build_daily_report_email(
        assessment=assessment,
        mode=mode,
        final_status=final_status,
        total_discovered=total_discovered,
        pending_new_count=pending_new_count,
        pending_updated_count=pending_updated_count,
        downloaded_count=downloaded_count,
        changes=changes,
        run_failures=run_failures,
        is_test=is_test,
    )
    resp = send_ses_email(subject=subject, text_body=text_body, html_body=html_body)
    logger.info(
        f"Relatório enviado por e-mail via Amazon SES para {config.REPORT_EMAIL_TO} "
        f"(MessageId: {resp.get('MessageId', 'ok')})."
    )
    return True
