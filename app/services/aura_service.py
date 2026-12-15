from sqlalchemy.orm import Session

from app.models.aura import AuraTransaction
from app.models.user import User


def calculate_aura(challenge) -> int:
    difficulty_bonus = {
        "EASY": 0,
        "BEGINNER": 0,
        "MEDIUM": 150,
        "INTERMEDIATE": 150,
        "HARD": 300,
        "ADVANCED": 300,
        "EXTREME": 500,
    }
    bonus = difficulty_bonus.get(str(challenge.difficulty_level).upper(), 0)

    effort_min = challenge.estimated_effort_min_minutes
    effort_max = challenge.estimated_effort_max_minutes
    if effort_min is None and effort_max is None:
        effort_minutes = None
    elif effort_min is None:
        effort_minutes = effort_max
    elif effort_max is None:
        effort_minutes = effort_min
    else:
        effort_minutes = (effort_min + effort_max) / 2

    if effort_minutes is None:
        effort_aura = 800
    elif effort_minutes <= 60:
        effort_aura = 800
    elif effort_minutes <= 180:
        effort_aura = 1000
    elif effort_minutes <= 480:
        effort_aura = 3000
    elif effort_minutes <= 1200:
        effort_aura = 5000
    elif effort_minutes <= 3000:
        effort_aura = 6000
    elif effort_minutes <= 6000:
        effort_aura = 10000
    else:
        effort_aura = 15000

    return min(effort_aura + bonus, 15000)


def award_aura(
    db: Session,
    user: User,
    amount: int,
    reason: str,
    reference_type: str | None = None,
    reference_id: str | None = None,
) -> AuraTransaction:
    transaction = AuraTransaction(
        user_id=user.id,
        amount=amount,
        reason=reason,
        reference_type=reference_type,
        reference_id=reference_id,
    )
    user.aura_points += amount
    db.add(transaction)
    return transaction