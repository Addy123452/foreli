"""Prediction endpoints for the Foreli API."""
import json
from datetime import datetime
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import schemas
from ..auth import get_current_user
from ..db import get_db
from ..domains import UnsupportedDomain, domain_catalog, resolve_domain
from ..engine import refresh_predictions
from ..forecast_log import scorecard
from ..clocks import resolve_zone, local_time, local_task
from ..deadlines import completions, deadline_summary
from ..utils import now_iso, parse_dt

router = APIRouter(prefix="/predictions", tags=["predictions"])

ORDER_BY = "CASE risk_level WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, created_at DESC"


def _from_row(row) -> dict:
    d = dict(row)
    d["factors"] = json.loads(d.get("factors") or "[]")
    d["related_task_ids"] = json.loads(d.get("related_task_ids") or "[]")
    return d


def _list(db, status: str, user_id: int):
    if status == "all":
        sql = f"SELECT * FROM predictions WHERE user_id = ? ORDER BY {ORDER_BY}"
        rows = db.execute(sql, (user_id,)).fetchall()
    else:
        sql = f"SELECT * FROM predictions WHERE status = ? AND user_id = ? ORDER BY {ORDER_BY}"
        rows = db.execute(sql, (status, user_id)).fetchall()
    return [_from_row(r) for r in rows]


@router.get("", response_model=List[schemas.Prediction])
def list_predictions(
    request: Request,
    status: str = Query(default="active"),
    domain: str = Query(default="personal"),
    user=Depends(get_current_user),
    db=Depends(get_db, scope="function"),
):
    if status not in ("active", "resolved", "all"):
        raise HTTPException(status_code=400, detail="status must be one of: active, resolved, all")
    try:
        resolve_domain(domain)
    except UnsupportedDomain as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    refresh_predictions(db, user_id=user["id"], zone=resolve_zone(request.headers.get("X-Foreli-Timezone")))
    return _list(db, status, user["id"])


@router.post("/refresh", response_model=List[schemas.Prediction])
def refresh(request: Request, user=Depends(get_current_user), db=Depends(get_db, scope="function")):
    refresh_predictions(db, user_id=user["id"], zone=resolve_zone(request.headers.get("X-Foreli-Timezone")))
    return _list(db, "active", user["id"])


@router.get("/domains")
def list_domains():
    """List implemented prediction domains and explicitly unsupported ones."""
    return domain_catalog()


@router.get("/analytics")
def analytics(request: Request, user=Depends(get_current_user), db=Depends(get_db, scope="function")):
    """Prediction analytics computed from stored predictions (real data).

    No values are fabricated: with no feedback recorded, accuracy is ``None``.
    """
    rows = db.execute(
        "SELECT * FROM predictions WHERE user_id = ?", (user["id"],)
    ).fetchall()
    total = len(rows)
    active = resolved = 0
    by_type = {
        name: {"total": 0, "active": 0, "resolved": 0, "rated": 0, "accurate": 0}
        for name in resolve_domain("personal")[1]["prediction_types"]
    }
    by_risk = {"low": 0, "medium": 0, "high": 0}
    resolve_hours = []
    feedback = {"accurate": 0, "partial": 0, "inaccurate": 0}

    for r in rows:
        status = r["status"]
        if status == "active":
            active += 1
        elif status == "resolved":
            resolved += 1

        by_risk[r["risk_level"]] = by_risk.get(r["risk_level"], 0) + 1

        bucket = by_type.setdefault(r["type"], {"total": 0, "active": 0, "resolved": 0, "rated": 0, "accurate": 0})
        bucket["total"] += 1
        if status in ("active", "resolved"):
            bucket[status] += 1

        if status == "resolved" and r["resolved_at"]:
            created = parse_dt(r["created_at"])
            resolved_at = parse_dt(r["resolved_at"])
            if created and resolved_at:
                resolve_hours.append((resolved_at - created).total_seconds() / 3600.0)

        if r["feedback"] in feedback:
            feedback[r["feedback"]] += 1
            bucket["rated"] += 1
            bucket["accurate"] += int(r["feedback"] == "accurate")

    for bucket in by_type.values():
        bucket["feedback_accuracy"] = (
            round(bucket["accurate"] / bucket["rated"], 3) if bucket["rated"] else None
        )
    zone = resolve_zone(request.headers.get("X-Foreli-Timezone"))
    history = [local_task(row, zone) for row in db.execute(
        """SELECT status, completed_at, created_at, due_at FROM tasks
           WHERE user_id = ? AND status = 'done' ORDER BY id""", (user["id"],)
    )]

    feedback_total = sum(feedback.values())
    avg_hours = round(sum(resolve_hours) / len(resolve_hours), 2) if resolve_hours else None
    accuracy = round(feedback["accurate"] / feedback_total, 3) if feedback_total else None

    return {
        "generated_at": now_iso(),
        "total": total,
        "active": active,
        "resolved": resolved,
        "by_type": by_type,
        "deadline_replay": deadline_summary(completions(history, local_time(datetime.now(), zone))),
        "live_deadlines": scorecard(db, user["id"]),
        "by_risk": by_risk,
        "resolution": {"resolved": len(resolve_hours), "avg_hours": avg_hours},
        "feedback": {**feedback, "total": feedback_total, "accuracy": accuracy},
        "note": (
            "Ratings reflect user feedback. Deadline replay estimates the next outcome "
            "using earlier completions and the deadlines currently saved."
        ),
    }


@router.get("/{prediction_id}", response_model=schemas.Prediction)
def get_prediction(
    prediction_id: int, user=Depends(get_current_user), db=Depends(get_db, scope="function")
):
    row = db.execute(
        "SELECT * FROM predictions WHERE id = ? AND user_id = ?",
        (prediction_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Prediction {prediction_id} not found")
    return _from_row(row)


@router.post("/{prediction_id}/feedback", response_model=schemas.Prediction)
def submit_feedback(
    prediction_id: int, payload: schemas.FeedbackIn, user=Depends(get_current_user), db=Depends(get_db, scope="function")
):
    """Record user feedback (accurate / partial / inaccurate) for a prediction.

    This is user feedback only; it does not retrain any model.
    """
    row = db.execute(
        "SELECT * FROM predictions WHERE id = ? AND user_id = ?",
        (prediction_id, user["id"]),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Prediction {prediction_id} not found")
    if payload.outcome:
        db.execute(
            "UPDATE predictions SET feedback = ?, actual_outcome = ? WHERE id = ?",
            (payload.feedback, payload.outcome, prediction_id),
        )
    else:
        db.execute(
            "UPDATE predictions SET feedback = ? WHERE id = ?",
            (payload.feedback, prediction_id),
        )
    row = db.execute("SELECT * FROM predictions WHERE id = ?", (prediction_id,)).fetchone()
    return _from_row(row)
