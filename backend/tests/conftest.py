import os
import sys

import pytest

from app.rally_detection import RallyDetector

# Tests laufen aus backend/ heraus: app-Paket auffindbar machen,
# unabhängig vom aktuellen Arbeitsverzeichnis.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def detector():
    return RallyDetector()
