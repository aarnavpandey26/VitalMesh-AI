from fastapi import APIRouter

from app.api.v1 import (
    auth,
    copilot,
    dashboard,
    hospitals,
    intelligence,
    inter_hospital,
    inventory,
    medicines,
    operations,
    procurement,
    redistribution,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(dashboard.router)
api_router.include_router(hospitals.router)
api_router.include_router(medicines.router)
api_router.include_router(inventory.router)
api_router.include_router(redistribution.router)
api_router.include_router(inter_hospital.router)
api_router.include_router(operations.router)
api_router.include_router(procurement.router)
api_router.include_router(intelligence.router)
api_router.include_router(copilot.router)
