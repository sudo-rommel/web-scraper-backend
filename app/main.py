from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.scraper.workflow import start_scheduler
from app.api.endpoints import router as api_router
from app.api.quotes import router as quotes_router
from app.api.alert_routes import alert_router

app = FastAPI(
    title="web-scraper-cirion API",
    description="Backend para el Web Scraper de componentes IT de Cirion Technologies",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Conectando las rutas creadas
app.include_router(api_router, prefix="/api")
app.include_router(quotes_router, prefix="/api")
app.include_router(alert_router, prefix="/api")

@app.on_event("startup")
async def startup_event():
    try:
        from app.db.database import engine, Base
        import app.models.models
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except Exception as e:
        print(f"Advertencia al inicializar tablas: {e}")
    start_scheduler()
    print("\n" + "="*50)
    print("SERVIDOR WEB SCRAPER INICIADO")
    print("="*50)
    print("API Principal: http://127.0.0.1:8000")
    print("Documentacion Swagger: http://127.0.0.1:8000/docs")
    print("="*50 + "\n")

@app.get("/")
async def root():
    return {"message": "¡API funcionando correctamente! Lista para conectar el scraper."}
