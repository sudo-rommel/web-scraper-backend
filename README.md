# web-scraper-cirion — Backend (`feature/sprint1-sprint5-rbac`)

Backend del sistema inteligente de monitoreo de precios y adquisiciones de hardware IT para **Cirion Technologies**.

Esta rama (`feature/sprint1-sprint5-rbac`) completa:
- **Sprint 1 (`SCRAP-01` a `SCRAP-05`):** programación recurrente independiente por proveedor (`APScheduler`), panel de monitoreo/logs paginados con métricas HTTP y latencia, reintentos con backoff exponencial (`1s/2s/4s`) + rotación de cabeceras + semáforo de 2 peticiones concurrentes por dominio, enriquecimiento de fichas (imagen, stock, garantía, condición `NEW`) y cola asíncrona con disparo manual bajo demanda.
- **Sprint 5 (`ALERT-01` a `ALERT-05`):** motor automático de evaluación de reglas (`PRICE_BELOW`, `PRICE_ABOVE`, `PRICE_DROP_PCT`, `STOCK_RECOVERY`), notificaciones en tiempo real vía **SSE**, conector **Bot de Telegram** con botones inline y comando `/status`, plantillas HTML responsivas con **Jinja2 + `aiosmtplib`**, control de frecuencia 24h (excepción >5%), **Snooze** (`24h`/`7d`/`indefinite`) e histórico de 30 días (`alert_logs`).
- **Módulo de Seguridad Transversal (RBAC):** autenticación JWT (HS256) con hashing PBKDF2-SHA256 validada en tiempo real contra la tabla `users` para los roles `ADMIN`, `ANALYST` y `VIEWER`.

---

## Tecnologías Principales

- **FastAPI + Uvicorn:** API REST asíncrona y streaming SSE (`/api/alerts/stream`).
- **SQLAlchemy 2 (asyncio) + `asyncpg`:** ORM asíncrono para PostgreSQL (3FN).
- **APScheduler + `aiolimiter`:** programación recurrente por proveedor y rate limiting.
- **`aiohttp` + `BeautifulSoup4` + `httpx`:** extracción resiliente y cliente Telegram.
- **Jinja2 + `aiosmtplib`:** renderizado y envío asíncrono de correos HTML.
- **Pytest + `pytest-asyncio` + `aiosqlite`:** suite de pruebas unitarias y E2E.

---

## Requisitos Previos

- **Git**
- **Python 3.11+**
- **Docker Desktop** *(solo si usarás PostgreSQL local; si usas Supabase o PostgreSQL remoto, no es necesario)*

---

## Paso a Paso para Ejecutar Localmente (desde cero)

### 1. Clonar la rama del proyecto
```powershell
git clone -b feature/sprint1-sprint5-rbac https://github.com/Edudev2004/web-scraper-backend.git
cd web-scraper-backend
```

*(Si ya tenías el repositorio clonado, ejecuta `git fetch origin` y luego `git checkout feature/sprint1-sprint5-rbac`.)*

### 2. Configurar variables de entorno (`.env`)
```powershell
copy .env.example .env
```

Elige una de las dos opciones de base de datos:

- **Opción A — PostgreSQL local con Docker (puerto `5433`):**
  Asegúrate de tener Docker Desktop abierto y ejecuta:
  ```powershell
  docker-compose up -d
  ```
  Las credenciales por defecto en `.env.example` ya coinciden con `docker-compose.yml`.

- **Opción B — Base de datos remota (Supabase / PostgreSQL existente):**
  Abre `.env` y define `DATABASE_URL`:
  ```env
  DATABASE_URL=postgresql+asyncpg://USUARIO:PASSWORD@HOST:PUERTO/NOMBRE_BD
  ```

> **Telegram y Correo SMTP (opcionales):** si configuras `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` y `SMTP_*` en `.env`, los avisos se despachan en vivo. Si los dejas vacíos, el sistema opera sin fallos en modo `SIMULATED`, generando la vista previa HTML y el payload de Telegram para la demostración.

### 3. Crear entorno virtual e instalar dependencias
```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
```

### 4. Iniciar el servidor FastAPI
```powershell
uvicorn app.main:app --reload
```

Al iniciar por primera vez, `app/db/init_db.py` ejecuta de forma idempotente:
1. Creación de tablas faltantes (`users`, `alert_rules`, `alert_events`, `alert_logs`, etc.) y migración no destructiva de columnas (`scraping_interval_hours`, `next_run_at`).
2. Sembrado de catálogos base (monedas `USD`/`PEN`, tipos de cambio, marcas, categorías, proveedores y 2 equipos IT de ejemplo).
3. Sembrado de las 3 cuentas de demostración por rol en `users`.

- **API:** `http://127.0.0.1:8000`
- **Documentación Swagger:** `http://127.0.0.1:8000/docs`

---

## Credenciales de Demostración (Tabla `users`)

| Rol | Usuario | Correo | Contraseña | Acceso |
|---|---|---|---|---|
| `ADMIN` | `admin` | `admin@cirion.com` | `Admin123!` | Control total (incluye gestión de usuarios/roles y programación de proveedores) |
| `ANALYST` | `analista` | `analista@cirion.com` | `Analista123!` | Ejecuta scraping, CRUD de productos y reglas de alerta |
| `VIEWER` | `viewer` | `viewer@cirion.com` | `Viewer123!` | Solo lectura (HTTP 403 en acciones de escritura o disparo de scraping) |

---

## Principales Endpoints

- **Seguridad / RBAC:** `POST /api/auth/login`, `GET /api/auth/me`, `PATCH /api/auth/preferences`, `GET/POST /api/users`, `PATCH /api/users/{id}/role`, `PATCH /api/users/{id}/status`.
- **Sprint 1 (Scraping & Monitoreo):** `POST /api/scrape/run`, `POST /api/scrape/vendor/{id}`, `POST /api/scrape/product/{id}`, `GET /api/scrape/jobs`, `GET /api/scraping-logs`, `PATCH /api/vendors/{id}/schedule`, `GET /api/deals`.
- **Sprint 5 (Alertas & Notificaciones):** `GET/POST/PUT/DELETE /api/alerts/rules`, `PATCH /api/alerts/rules/{id}/toggle`, `POST /api/alerts/rules/{id}/snooze`, `GET /api/alerts/events`, `GET /api/alerts/events/{id}/email-preview`, `GET /api/alerts/logs`, `POST /api/alerts/simulate-price`, `POST /api/alerts/test-telegram`, `POST /api/alerts/test-email`, `GET /api/alerts/stream`.

---

## Ejecutar Pruebas Automatizadas

```powershell
.\venv\Scripts\activate
pytest -v
```
Ejecuta las pruebas unitarias de scrapers/parsers, políticas de reintento, evaluación de alertas/rate-limit/snooze, seguridad JWT y el flujo E2E completo (`37 passed`).

---

## Estructura del Proyecto

```text
app/
├── api/
│   ├── auth_routes.py     # Login JWT y gestión de usuarios/roles (tabla users)
│   ├── endpoints.py       # Catálogo, proveedores, cola de scraping y logs paginados
│   └── alert_routes.py    # Reglas de alerta, eventos, logs 30d, SSE, Telegram y Email
├── core/
│   └── security.py        # PBKDF2-SHA256, JWT HS256 y dependencias RBAC en tiempo real
├── db/
│   ├── database.py        # Engine asíncrono PostgreSQL
│   └── init_db.py         # Migración segura y seed inicial idempotente
├── models/models.py       # Modelos SQLAlchemy (3FN + users + alert_*)
├── schemas/schemas.py     # Esquemas Pydantic v2
├── scraper/
│   ├── base_strategy.py   # Backoff exponencial, rotación headers y semáforo por dominio
│   ├── engine.py          # Orquestador Factory/Strategy
│   ├── workflow.py        # APScheduler por proveedor + ScrapeJobManager + hook alertas
│   └── vendors/           # amazon.py, mercadolibre.py, legrand.py, wesco_anixter.py
├── services/
│   ├── alert_engine.py    # Evaluador matemático, rate-limit 24h, snooze y hub SSE
│   ├── email_service.py   # Renderizado Jinja2 + envío aiosmtplib
│   └── telegram_service.py# Cliente Bot API (httpx) con botones inline
└── templates/
    └── alert_email.html   # Plantilla HTML responsiva para correos
```
