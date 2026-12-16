"""FastAPI router exports."""

from .analytics import router as analytics_router
from .disruption import router as disruption_router
from .network import router as network_router
from .overrides import router as overrides_router
from .simulation import router as simulation_router
from .timetable import router as timetable_router
from .websocket import router as websocket_router

__all__ = [
    "analytics_router",
    "disruption_router",
    "network_router",
    "overrides_router",
    "simulation_router",
    "timetable_router",
    "websocket_router",
]
