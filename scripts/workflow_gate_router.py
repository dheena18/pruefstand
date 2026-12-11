"""Gate-router workflow rules of the guard (T0.2/T6.2b, D1524), split from ``check_workflows``."""

import re

from workflow_model import Doc, environment, jobs, steps, strings, triggers
from workflow_policy import (
    APP_TOKEN_ACTION,
    FETCH_PR_CODE,
    GATE_ROUTER,
    GATE_ROUTER_ENV,
    GATE_ROUTER_RECORD,
    GATE_ROUTER_SECRETS,
)

SECRET_REF = re.compile(r"secrets(?:\s*\.\s*|\s*\[\s*['\"])(\w+)", re.IGNORECASE)


def is_action(step: Doc, prefix: str) -> bool:
    """True if the step's ``uses:`` starts with ``prefix`` (case-insensitive)."""
    return str(step.get("uses", "")).lower().startswith(prefix)


def _gate_router_job(job_id: str, job: Doc) -> list[str]:
    out = []
    if job.get("permissions") != {"actions": "read", "pull-requests": "read"}:
        out.append(
            f"job {job_id}: permissions must be exactly {{actions: read, pull-requests: read}}"
        )
    if environment(job) != GATE_ROUTER_ENV:
        out.append(f"job {job_id}: environment must be {GATE_ROUTER_ENV}")
    if "uses" in job:
        out.append(f"job {job_id}: {GATE_ROUTER} must not call a reusable workflow (uses)")
    for step in steps(job):
        if is_action(step, "actions/checkout"):
            out.append(f"job {job_id}: {GATE_ROUTER} must not use actions/checkout")
        if is_action(step, "./"):
            out.append(f"job {job_id}: {GATE_ROUTER} must not use a local action")
        if is_action(step, "actions/download-artifact") or FETCH_PR_CODE.search(
            str(step.get("run", ""))
        ):
            out.append(f"job {job_id}: {GATE_ROUTER} fetches PR code")
        refs = SECRET_REF.findall("\n".join(strings(step)))
        if any(r.upper().startswith("BOT_APP_") for r in refs) and not is_action(
            step, APP_TOKEN_ACTION
        ):
            out.append(f"job {job_id}: secrets.BOT_APP_* only in a create-github-app-token step")
    return out


def gate_router(name: str, doc: Doc) -> list[str]:
    """Rules for ``gate-router.yml`` (workflow_run only, no checkout, exact permissions)."""
    if name != GATE_ROUTER:
        return []
    out = [] if doc.get("permissions") == {} else ["top-level permissions must be {}"]
    if {str(t) for t in triggers(doc)} != {"workflow_run"}:
        out.append("the only trigger of gate-router.yml must be workflow_run (D1524)")
    for ref in sorted(set(SECRET_REF.findall("\n".join(strings(doc))))):
        if ref.upper() not in GATE_ROUTER_SECRETS:
            out.append(f"secrets.{ref}: only BOT_APP_ID and BOT_APP_KEY may be referenced")
    for job_id, job in jobs(doc).items():
        out += _gate_router_job(job_id, job)
    return out


def gate_router_record(name: str, doc: Doc) -> list[str]:
    """The ``pull_request`` half holds no token scope, no secret and no repository code (D1524)."""
    if name != GATE_ROUTER_RECORD:
        return []
    out = [] if doc.get("permissions") == {} else ["top-level permissions must be {}"]
    if {str(t) for t in triggers(doc)} != {"pull_request"}:
        out.append("the only trigger of gate-router-record.yml must be pull_request")
    if re.search(r"secrets\s*[.\[]", "\n".join(strings(doc)), re.IGNORECASE):
        out.append("gate-router-record.yml must not reference any secret")
    for job_id, job in jobs(doc).items():
        if job.get("permissions") != {}:
            out.append(f"job {job_id}: permissions must be {{}}")
        if "environment" in job or "uses" in job:
            out.append(f"job {job_id}: no environment and no reusable workflow")
        for step in steps(job):
            if is_action(step, "actions/checkout") or is_action(step, "./"):
                out.append(f"job {job_id}: gate-router-record.yml runs no repository code")
    return out


def record_name_clash(name: str, doc: Doc) -> list[str]:
    """No other workflow may carry the workflow name the router listens to (D1524)."""
    if name != GATE_ROUTER_RECORD and doc.get("name") == GATE_ROUTER_RECORD.removesuffix(".yml"):
        return ["the workflow name gate-router-record belongs to gate-router-record.yml only"]
    return []
