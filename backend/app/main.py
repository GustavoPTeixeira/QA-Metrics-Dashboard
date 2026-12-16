import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.metrics import router as metrics_router
from app.api.ingest import router as ingest_router
from app.api.webhooks import router as webhooks_router
from app.api.connectors import router as connectors_router
from app.api.connections import recover_interrupted_syncs, router as connections_router, scheduler_enabled
from app.api.sync_scheduler import SyncScheduler


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Syncs em segundo plano rodam neste processo: os que estavam no meio quando ele caiu não terminam
    recover_interrupted_syncs()
    scheduler = SyncScheduler() if scheduler_enabled() else None
    if scheduler:
        scheduler.start()
    try:
        yield
    finally:
        if scheduler:
            scheduler.stop()


app = FastAPI(
    title="QA Metrics Dashboard API",
    description="API de Governança de Qualidade de Engenharia",
    version="1.0.0",
    lifespan=lifespan,
)

# Configuração de CORS para permitir requisições do Frontend.
# "*" junto com allow_credentials liberaria qualquer site a chamar a API com credenciais,
# então as origens vêm de CORS_ORIGINS (lista separada por vírgula).
CORS_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registra os endpoints com prefixo /api
app.include_router(metrics_router, prefix="/api")
app.include_router(ingest_router, prefix="/api")
app.include_router(webhooks_router, prefix="/api")
app.include_router(connectors_router, prefix="/api")
app.include_router(connections_router, prefix="/api")


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "qa-metrics-dashboard"}