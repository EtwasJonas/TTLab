import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.main import _get_match_or_404


def test_get_match_or_404_raises_404():
    db = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=result)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_get_match_or_404(999, db))
    assert exc.value.status_code == 404
