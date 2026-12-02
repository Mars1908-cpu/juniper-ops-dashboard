import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Form, Request, BackgroundTasks, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import database, crypto, scheduler, emailer, demo_data, auth

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

BASE_DIR = __file__.rsplit("/", 1)[0]
templates = Jinja2Templates(directory=f"{BASE_DIR}/templates")

SUGGESTED_COMMANDS = [
    ("show chassis environment", "Chassis power/temperature/fan health"),
    ("show chassis power", "Power supply status"),
    ("show chassis routing-engine", "Routing engine CPU/memory/temperature"),
    ("show bgp neighbor", "Detailed per-peer BGP state"),
    ("show route summary", "Routing table summary"),
    ("show interfaces terse", "Quick interface up/down status"),
    ("show system alarms", "System-level alarms (separate from chassis alarms)"),
    ("show log messages | last 50", "Recent log tail"),
    ("show lldp neighbors", "Directly connected neighbor discovery"),
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    database.init_db()
    auth.ensure_admin_exists()
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="Juniper Ops Dashboard", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=auth.get_session_secret(), max_age=60 * 60 * 12)
app.mount("/static", StaticFiles(directory=f"{BASE_DIR}/static"), name="static")


def require_admin_page(request: Request):
    """For routes that render/redirect HTML. Returns a RedirectResponse if not
    logged in, else None."""
    if not auth.is_admin(request):
        return RedirectResponse(url=f"/admin/login?next={request.url.path}", status_code=303)
    return None


def require_admin_api(request: Request):
    """For routes called via fetch() that expect JSON. Returns a 401 JSONResponse
    if not logged in, else None."""
    if not auth.is_admin(request):
        return JSONResponse({"ok": False, "message": "Admin login required."}, status_code=401)
    return None


@app.get("/")
def root():
    return RedirectResponse(url="/switches")


@app.get("/switches")
def list_switches(request: Request):
    switches = database.get_switches()
    enriched = []
    for sw in switches:
        latest = database.get_latest_collection(sw["id"])
        issues = json.loads(latest["issues_json"]) if latest and latest.get("issues_json") else []
        enriched.append({**sw, "latest": latest, "issue_count": len(issues)})
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "switches": enriched,
            "email_configured": emailer.is_configured(),
            "active": "switches",
            "is_admin": auth.is_admin(request),
        },
    )


@app.post("/switches")
def add_switch(
    request: Request,
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    host: str = Form(...),
    port: int = Form(22),
    username: str = Form(...),
    password: str = Form(...),
):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    if database.get_switch_by_name(name):
        raise HTTPException(status_code=400, detail="A switch with this name already exists")
    password_enc = crypto.encrypt(password)
    switch_id = database.add_switch(name, host, port, username, password_enc)
    background_tasks.add_task(scheduler.collect_one, switch_id)
    return RedirectResponse(url="/switches", status_code=303)


@app.post("/switches/demo")
def add_demo_switch(request: Request):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    switch_id = demo_data.seed_demo_switch()
    return RedirectResponse(url=f"/switches/{switch_id}", status_code=303)


@app.post("/switches/{switch_id}/delete")
def remove_switch(request: Request, switch_id: int):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    database.delete_switch(switch_id)
    return RedirectResponse(url="/switches", status_code=303)


@app.post("/switches/{switch_id}/collect")
def trigger_collect(request: Request, switch_id: int, background_tasks: BackgroundTasks):
    unauthorized = require_admin_api(request)
    if unauthorized:
        return unauthorized
    if not database.get_switch(switch_id):
        raise HTTPException(status_code=404, detail="Switch not found")
    background_tasks.add_task(scheduler.collect_one, switch_id)
    return {"status": "collection started"}


@app.get("/switches/{switch_id}")
def switch_dashboard(request: Request, switch_id: int):
    switch = database.get_switch(switch_id)
    if not switch:
        raise HTTPException(status_code=404, detail="Switch not found")
    return templates.TemplateResponse(
        "dashboard.html",
        {"request": request, "switch": switch, "active": "switches", "is_admin": auth.is_admin(request)},
    )


# ---- admin login / logout ------------------------------------------------

@app.get("/admin/login")
def admin_login_page(request: Request, next: str = "/switches", error: str = None):
    return templates.TemplateResponse(
        "admin_login.html", {"request": request, "next": next, "error": error, "active": "admin"}
    )


@app.post("/admin/login")
def admin_login_submit(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/switches")):
    if auth.verify_admin(username, password):
        request.session["admin"] = True
        return RedirectResponse(url=next or "/switches", status_code=303)
    return RedirectResponse(url=f"/admin/login?next={next}&error=1", status_code=303)


@app.post("/admin/logout")
def admin_logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/switches", status_code=303)


# ---- manage commands page (admin only) -----------------------------------

@app.get("/admin/commands")
def commands_page(request: Request):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    commands = database.get_custom_commands()
    existing_texts = {c["command_text"] for c in commands}
    suggestions = [
        {"command": cmd, "description": desc}
        for cmd, desc in SUGGESTED_COMMANDS
        if cmd not in existing_texts
    ]
    return templates.TemplateResponse(
        "admin_commands.html",
        {
            "request": request,
            "commands": commands,
            "suggestions": suggestions,
            "active": "commands",
            "is_admin": True,
        },
    )


@app.post("/admin/commands")
def add_command(request: Request, command_text: str = Form(...), label: str = Form("")):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    command_text = command_text.strip()
    if command_text:
        try:
            database.add_custom_command(command_text, label.strip() or None)
        except Exception:
            pass  # likely a duplicate (UNIQUE constraint) - ignore
    return RedirectResponse(url="/admin/commands", status_code=303)


@app.post("/admin/commands/{command_id}/delete")
def delete_command(request: Request, command_id: int):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    database.delete_custom_command(command_id)
    return RedirectResponse(url="/admin/commands", status_code=303)


# ---- email settings page (admin only) ------------------------------------

@app.get("/settings/email")
def email_settings_page(request: Request):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    settings = database.get_email_settings() or {}
    return templates.TemplateResponse(
        "email_setup.html",
        {
            "request": request,
            "settings": settings,
            "configured": emailer.is_configured(),
            "active": "email",
            "is_admin": True,
        },
    )


@app.post("/settings/email")
def save_email_settings(
    request: Request,
    smtp_host: str = Form(...),
    smtp_port: int = Form(587),
    security: str = Form("starttls"),
    smtp_username: str = Form(""),
    smtp_password: str = Form(""),
    from_address: str = Form(...),
    to_addresses: str = Form(...),
    send_daily_summary: bool = Form(False),
    send_alerts: bool = Form(False),
):
    redirect = require_admin_page(request)
    if redirect:
        return redirect
    existing = database.get_email_settings()
    password_enc = existing.get("smtp_password_enc") if existing else None
    if smtp_password:
        password_enc = crypto.encrypt(smtp_password)

    database.save_email_settings(
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        security=security,
        smtp_username=smtp_username,
        smtp_password_enc=password_enc,
        from_address=from_address,
        to_addresses=to_addresses,
        send_daily_summary=1 if send_daily_summary else 0,
        send_alerts=1 if send_alerts else 0,
    )
    return RedirectResponse(url="/settings/email", status_code=303)


@app.post("/settings/email/test")
def test_email_settings(request: Request):
    unauthorized = require_admin_api(request)
    if unauthorized:
        return unauthorized
    ok, message = emailer.send_test_email()
    return {"ok": ok, "message": message}


# ---- JSON API for the dashboard (public, view-only) ----------------------

@app.get("/api/switches/{switch_id}/summary")
def api_summary(switch_id: int):
    switch = database.get_switch(switch_id)
    if not switch:
        raise HTTPException(status_code=404, detail="Switch not found")
    latest = database.get_latest_collection(switch_id)
    if not latest:
        return {"switch": switch["name"], "status": "no_data"}
    return {
        "switch": switch["name"],
        "status": latest["status"],
        "error_message": latest["error_message"],
        "collected_at": latest["collected_at"],
        "summary": json.loads(latest["summary_json"]) if latest["summary_json"] else {},
        "raw": json.loads(latest["raw_json"]) if latest["raw_json"] else {},
        "issues": json.loads(latest["issues_json"]) if latest["issues_json"] else [],
    }


@app.get("/api/switches/{switch_id}/history")
def api_history(switch_id: int, metric: str, limit: int = 200):
    if not database.get_switch(switch_id):
        raise HTTPException(status_code=404, detail="Switch not found")
    return database.get_metric_history(switch_id, metric, limit)


@app.get("/api/switches/{switch_id}/collections")
def api_collections(switch_id: int, limit: int = 30):
    if not database.get_switch(switch_id):
        raise HTTPException(status_code=404, detail="Switch not found")
    return database.get_collection_history(switch_id, limit)
