from fastapi import APIRouter, Depends

from app.api.deps import current_player, get_today
from app.db.models import Player
from app.domain import expressions
from app.schemas import ExpressionsTodayOut

router = APIRouter(prefix="/api/expressions/today")


@router.get("", response_model=ExpressionsTodayOut)
def today_expressions(player: Player = Depends(current_player), today: int = Depends(get_today)):
    return ExpressionsTodayOut.model_validate({"today": expressions.for_day(today), "recent": expressions.recent(today)})
