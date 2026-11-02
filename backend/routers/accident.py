"""Accident risk indicator endpoints for Foreli.

Computes a relative commuting/travel risk indicator from the user's profile
(quiz data at registration) and the forecasted weather. Not professional advice.
Public endpoint — works with or without authentication (demo mode when not logged in).
"""
from fastapi import APIRouter, Depends, HTTPException

from .. import schemas
from ..auth import get_current_user_optional
from ..db import get_db
from ..accident_risk import compute_accident_risk

router = APIRouter(prefix="/accident-risk", tags=["accident-risk"])


def _get_profile(db, user_id):
    if user_id is None:
        return None
    row = db.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


@router.get("/", response_model=schemas.AccidentRiskOut)
def accident_risk(user=Depends(get_current_user_optional), db=Depends(get_db)):
    """Return today's accident risk indicator.

    Works with or without a logged-in user. Without a profile, returns a
    demo/low-risk result based on no factors.
    """
    user_id = user["id"] if user else None
    profile = _get_profile(db, user_id)
    if profile is None:
        return compute_accident_risk({})

    city = profile.get("city")
    calc_profile = {k: v for k, v in profile.items()
                    if k not in ("id", "user_id", "created_at")}
    return compute_accident_risk(calc_profile, city=city)
