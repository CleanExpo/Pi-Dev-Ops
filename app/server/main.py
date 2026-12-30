"""Pi CEO — FastAPI entry point (RA-937).

This file is the thin assembler. All logic lives in focused modules:
  app_factory.py  — app object, middleware, startup/shutdown hooks
  models.py       — Pydantic request models
  routes/         — one file per concern

Public contract (Dockerfile + Railway reference `app.server.main:app`):
  `from app.server.main import app` must always work.
"""
from .app_factory import app  # noqa: F401  (re-exported for uvicorn / callers)

from .routes import auth, sessions, webhooks, triggers, scan_monitor, pipeline, utils, telegram_proxy, telegram_intake, mission_control, phone, swarm, margot, margot_assets, cost_report, delegate, elevenlabs, spec_pipeline, idea_pipeline, goal_ticket, youtube_intent, model_fabric, slack_bridge, client_plan
from .routes import mesh  # Nexus Mesh — fleet heartbeat + Mission Control
from .routes import mesh_ship  # RA-7377 — POST /api/mesh/ship
from .routes import mesh_brief  # GET /api/mesh/claim/brief — brief for a dispatcher-assigned claim
from .routes import mesh_lane_events  # mc-lane mod — POST/GET /api/mesh/lane-events
from .routes import mesh_run_alert  # RA-8885 — POST /api/mesh/run/held
from .routes import terminal  # Terminal Orchestrator read API — pane-UI backend (RA-7012)
from .routes import conversations  # Shared conversation brain — cross-machine digests
from .routes import wiki_sources  # Knowledge front door — cloud-reachable Sources/ intake
from .routes import routing  # RA-7434 — read-only role → model → cost view for Mission Control
from .routes import zte  # GET /api/zte/score — cached ZTE v2 score for the Mission Control badge
# health registers its routes directly on `app` via @app.get/@app.on_event decorators
from .routes import health  # noqa: F401
from .routes import health_full  # RA-1910 — /api/health/full endpoint
from .routes import health_ready  # UNI-2646 — /api/health/ready clone probe
from .routes import nexus as nexus_routes  # Phase A — Nexus onboarding + growth OS
from .routes import nexus_one_status  # RA-7539 — read-only synthetic status
from . import continuation_bridge  # noqa: F401 — internal Telegram/Margot rolling-horizon hook

from . import goal_analysis_worker  # UNI-3306 — async goal analysis (off unless GOAL_ANALYZE_ASYNC=1)
from .app_factory import _resilient


async def _start_goal_analysis() -> None:
    await goal_analysis_worker.start(_resilient)


app.router.add_event_handler("startup", _start_goal_analysis)

app.include_router(auth.router)
app.include_router(goal_ticket.router)
app.include_router(sessions.router)
app.include_router(webhooks.router)
app.include_router(triggers.router)
app.include_router(scan_monitor.router)
app.include_router(pipeline.router)
app.include_router(utils.router)
app.include_router(telegram_proxy.router)
app.include_router(telegram_intake.router)
app.include_router(mission_control.router)
app.include_router(phone.router)
app.include_router(swarm.router)
app.include_router(margot.router)  # RA-1871
app.include_router(margot_assets.router)
app.include_router(spec_pipeline.router)
app.include_router(client_plan.router)  # Signed, planning-only door for the Unite-Group client route
app.include_router(idea_pipeline.router)
app.include_router(elevenlabs.router)
app.include_router(cost_report.router)  # RA-1909
app.include_router(routing.router)  # RA-7434 — /api/routing
app.include_router(zte.router)  # /api/zte/score
app.include_router(health_full.router)  # RA-1910
app.include_router(health_ready.router)  # UNI-2646
app.include_router(delegate.router)  # RA-1631
app.include_router(nexus_routes.router)  # Phase A — /api/nexus/*
app.include_router(nexus_one_status.router)  # RA-7539 — /api/nexus-one/status only
app.include_router(youtube_intent.router)  # Intent-only YouTube -> UG-N knowledge catalog
app.include_router(mesh.router)  # Nexus Mesh — /api/mesh/*
app.include_router(mesh_ship.router)  # RA-7377 — POST /api/mesh/ship
app.include_router(mesh_brief.router)  # GET /api/mesh/claim/brief
app.include_router(mesh_lane_events.router)  # mc-lane mod — /api/mesh/lane-events
app.include_router(mesh_lane_events.mc_router)  # Claude lanes board — /api/mission-control/lane-events (session)
app.include_router(mesh_run_alert.router)  # RA-8885 — /api/mesh/run/held
app.include_router(terminal.router)  # Terminal Orchestrator read API — /api/terminal/* (RA-7012)
app.include_router(model_fabric.router)  # Mission Control Model Fabric telemetry
app.include_router(slack_bridge.router)  # Signed Slack <-> Telegram Margot bridge
app.include_router(conversations.router)  # Shared conversation brain — /api/conversations/*
app.include_router(wiki_sources.router)  # Knowledge front door — /api/wiki/*
app.include_router(nexus_routes.webhooks_router)  # Phase A — /webhooks/*

__all__ = ["app"]