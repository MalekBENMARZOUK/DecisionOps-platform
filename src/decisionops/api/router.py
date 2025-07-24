from fastapi import APIRouter

from decisionops.api.routes import audit, health, jobs, models

api_router = APIRouter()
api_router.include_router(audit.router)
api_router.include_router(health.router)
api_router.include_router(jobs.router)
api_router.include_router(models.router)
