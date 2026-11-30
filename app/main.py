import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.alert_routes import alert_router
from app.api.auth_routes import auth_router
from app.api.endpoints import router as api_router
from app.db.init_db import init_db
from app.scraper.workflow import start_scheduler, sync_vendor_schedules

app = FastAPI(
    title="web-scraper-cirion API",
    description="Backend para el Web Scraper de componentes IT de Cirion Technologies (Sprint 1, Sprint 5 y RBAC)",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Conectando los routers modulares
app.include_router(auth_router, prefix="/api", tags=["Seguridad y Roles (RBAC)"])
app.include_router(api_router, prefix="/api", tags=["Sprint 1 - Motor de Scraping y Catálogo"])
app.include_router(alert_router, prefix="/api")


@app.on_event("startup")
async def startup_event():
    if os.getenv("TESTING", "0") != "1":
        await init_db()
    start_scheduler()
    if os.getenv("TESTING", "0") != "1":
        await sync_vendor_schedules()
    print("\n" + "=" * 55)
    print("SERVIDOR WEB SCRAPER CIRION v2.0 INICIADO")
    print("=" * 55)
    print("API Principal: http://127.0.0.1:8000")
    print("Documentacion Swagger: http://127.0.0.1:8000/docs")
    print("=" * 55 + "\n")


@app.get("/")
async def root():
    return {"message": "¡API funcionando correctamente! Lista para conectar el scraper."}
