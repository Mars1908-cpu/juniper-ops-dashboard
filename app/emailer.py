import html
import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from . import database, crypto

logger = logging.getLogger("juniper_ops.emailer")


def is_configured() -> bool:
    s = database.get_email_settings()
    return bool(s and s.get("smtp_host") and s.get("from_address") and s.get("to_addresses"))


def _recipients(settings):
    return [a.strip() for a in (settings.get("to_addresses") or "").split(",") if a.strip()]


def send_email(subject: str, html_body: str) -> tuple:
    """Returns (ok: bool, message: str)."""
    settings = database.get_email_settings()
    if not settings or not settings.get("smtp_host"):
        return False, "Email is not configured yet."

    to_addrs = _recipients(settings)
    if not to_addrs:
        return False, "No recipient addresses configured."

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = settings.get("from_address") or settings.get("smtp_username")
    msg["To"] = ", ".join(to_addrs)
    msg.attach(MIMEText(html_body, "html"))

    host = settings["smtp_host"]
    port = settings.get("smtp_port") or 587
    security = settings.get("security") or "starttls"
    username = settings.get("smtp_username")
    password = crypto.decrypt(settings.get("smtp_password_enc") or "")

    try:
        if security == "ssl":
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=20, context=context) as server:
                if username:
                    server.login(username, password)
                server.sendmail(msg["From"], to_addrs, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                if security == "starttls":
                    server.starttls(context=ssl.create_default_context())
                if username:
                    server.login(username, password)
                server.sendmail(msg["From"], to_addrs, msg.as_string())
        return True, f"Email sent to {', '.join(to_addrs)}"
    except Exception as e:
        logger.exception("Failed to send email")
        return False, f"Failed to send email: {e}"


def send_test_email() -> tuple:
    html = """
    <div style="font-family:Segoe UI,Arial,sans-serif;">
      <h2 style="color:#2563eb;">Juniper Ops Dashboard</h2>
      <p>This is a test email from your Juniper Ops Dashboard email setup page.</p>
      <p style="color:#6b7280;font-size:13px;">If you received this, your SMTP settings are working correctly.</p>
    </div>
    """
    return send_email("Juniper Ops Dashboard - Test Email", html)


def _issue_list_html(issues):
    if not issues:
        return "<p style='color:#16a34a;'>No issues detected.</p>"
    items = "".join(f"<li style='margin-bottom:4px;'>{i}</li>" for i in issues)
    return f"<ul style='color:#dc2626;padding-left:20px;'>{items}</ul>"


def send_alert_email(switch_name: str, issues: list):
    subject = f"[ALERT] {switch_name}: {len(issues)} issue(s) detected"
    html = f"""
    <div style="font-family:Segoe UI,Arial,sans-serif;">
      <h2 style="color:#dc2626;">Alert: {switch_name}</h2>
      <p>The daily/on-demand check on <b>{switch_name}</b> found the following issue(s):</p>
      {_issue_list_html(issues)}
      <p style="color:#6b7280;font-size:13px;">Sent automatically by Juniper Ops Dashboard.</p>
    </div>
    """
    return send_email(subject, html)


def _custom_commands_html(switch_name: str, custom_commands: dict) -> str:
    if not custom_commands:
        return ""
    blocks = ""
    for cmd, output in custom_commands.items():
        blocks += f"""
        <div style="margin-bottom:14px;">
          <div style="font-family:Consolas,Monaco,monospace;font-size:12.5px;color:#2563eb;margin-bottom:4px;">{html.escape(cmd)}</div>
          <pre style="background:#f3f4f6;border:1px solid #e5e7eb;border-radius:6px;padding:10px 12px;font-size:11.5px;line-height:1.5;white-space:pre-wrap;word-break:break-word;margin:0;font-family:Consolas,Monaco,monospace;">{html.escape(output)}</pre>
        </div>
        """
    return f"""
    <div style="margin-top:10px;margin-bottom:22px;">
      <div style="font-weight:600;font-size:13.5px;margin-bottom:8px;">{html.escape(switch_name)} &mdash; custom command output</div>
      {blocks}
    </div>
    """


def send_daily_summary_email(results: list):
    """results: list of dicts with keys switch, status, issues, error_message, custom_commands."""
    rows = ""
    custom_sections = ""
    for r in results:
        status_color = "#16a34a" if r["status"] == "success" and not r["issues"] else ("#dc2626" if r["issues"] else "#f59e0b")
        issue_text = "; ".join(r["issues"]) if r["issues"] else ("OK" if r["status"] == "success" else r.get("error_message") or "Error")
        rows += f"""
        <tr>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;">{html.escape(r['switch'] or '')}</td>
          <td style="padding:8px;border-bottom:1px solid #e5e7eb;color:{status_color};">{html.escape(issue_text)}</td>
        </tr>
        """
        custom_sections += _custom_commands_html(r["switch"] or "", r.get("custom_commands") or {})

    custom_html = (
        f"""<h3 style="color:#2563eb;margin-top:28px;">Custom Command Output</h3>{custom_sections}"""
        if custom_sections else ""
    )

    body = f"""
    <div style="font-family:Segoe UI,Arial,sans-serif;">
      <h2 style="color:#2563eb;">Daily Juniper Status Summary</h2>
      <table style="border-collapse:collapse;width:100%;max-width:600px;">
        <thead>
          <tr>
            <th style="text-align:left;padding:8px;border-bottom:2px solid #e5e7eb;">Switch</th>
            <th style="text-align:left;padding:8px;border-bottom:2px solid #e5e7eb;">Status</th>
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
      {custom_html}
      <p style="color:#6b7280;font-size:13px;margin-top:16px;">Sent automatically by Juniper Ops Dashboard, 9:00 AM daily check.</p>
    </div>
    """
    return send_email("Daily Juniper Status Summary", body)
