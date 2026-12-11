"""graphse-admin Cloud Run entrypoint. Reuses api.main's ALREADY-registered
route objects (same closures, same DB calls - no duplicated logic, no risk
of the two copies drifting apart), filtered to just the admin-facing
paths, so this service can never serve a student route at all: a request
for /tutor/answer here is a plain 404, not merely unauthenticated.

Every admin route added here additionally REQUIRES current_admin (Google
login) via include_router's own dependencies= - reusing an APIRoute object
by appending it to a plain list does NOT retroactively apply a new
app-level dependency (FastAPI resolves each route's dependency graph once,
at the moment it's registered), so this goes through include_router
specifically because that's the supported way to layer an extra
dependency onto pre-built routes at inclusion time. /admin/auth/* (the
login flow itself) and /health (Cloud Run's liveness check) are the two
exceptions - see the two groups below.

api/main.py itself is untouched and keeps serving every route (student AND
admin), UNPROTECTED, for local dev - `uvicorn api.main:app` still works
exactly as before, including the existing admin.html dashboard with no
login flow. This file only matters for the SEPARATE Cloud Run deployment -
see docs/deployment/access-model.md.

Run with: uvicorn api.admin_app:app --port 8002
"""
import os
from pathlib import Path
from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from api.main import app as _full_app
from api.main import lifespan
from auth.deps import current_admin
app = FastAPI(title='GraphSE-Learn Admin API', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
_origins = [o.strip() for o in os.environ.get('ADMIN_CORS_ORIGINS', '').split(',') if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_origins or ['http://localhost:5173'], allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
PUBLIC_PREFIXES = ('/admin/auth', '/health')
ADMIN_PREFIXES = ('/admin',)
public_router = APIRouter()
protected_router = APIRouter()
for route in _full_app.routes:
    path = getattr(route, 'path', '')
    if any((path.startswith(p) for p in PUBLIC_PREFIXES)):
        public_router.routes.append(route)
    elif any((path.startswith(p) for p in ADMIN_PREFIXES)):
        protected_router.routes.append(route)
app.include_router(public_router)
app.include_router(protected_router, dependencies=[Depends(current_admin)])
_dist = Path(__file__).resolve().parent.parent / 'web' / 'dist'
if _dist.exists():
    app.mount('/assets', StaticFiles(directory=_dist / 'assets'), name='assets')

    @app.get('/', include_in_schema=False)
    @app.get('/admin.html', include_in_schema=False)
    def _serve_admin():
        return FileResponse(_dist / 'admin.html', headers={'Cache-Control': 'no-cache'})
