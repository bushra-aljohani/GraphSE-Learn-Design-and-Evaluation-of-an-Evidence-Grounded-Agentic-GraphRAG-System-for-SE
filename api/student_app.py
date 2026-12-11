"""graphse-student Cloud Run entrypoint. Reuses api.main's ALREADY-
registered route objects, filtered to everything EXCEPT /admin/* - a
participant hitting this service's URL cannot reach any admin/research
route at all (404, not merely unauthenticated), regardless of CORS or
other misconfiguration. See api/admin_app.py's docstring for why the two
split apps exist alongside an untouched api/main.py for local dev, and
docs/deployment/access-model.md for the full access model.

Run with: uvicorn api.student_app:app --port 8001
"""
import os
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from api.main import app as _full_app
from api.main import lifespan
import auth.deps as _auth_deps
_auth_deps.STRICT_MODE = True
app = FastAPI(title='GraphSE-Learn Student API', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
EXCLUDED_EXACT_PATHS = {'/students', '/retrieve', '/docs', '/redoc', '/openapi.json', '/docs/oauth2-redirect'}
for route in _full_app.routes:
    path = getattr(route, 'path', '')
    if path.startswith('/admin') or path in EXCLUDED_EXACT_PATHS:
        continue
    app.router.routes.append(route)
_dist = Path(__file__).resolve().parent.parent / 'web' / 'dist'
if _dist.exists():
    app.mount('/assets', StaticFiles(directory=_dist / 'assets'), name='assets')

    @app.get('/', include_in_schema=False)
    @app.get('/student6.html', include_in_schema=False)
    def _serve_student6():
        return FileResponse(_dist / 'student6.html', headers={'Cache-Control': 'no-cache'})
_origins = [o.strip() for o in os.environ.get('STUDENT_CORS_ORIGINS', '').split(',') if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_origins or ['http://localhost:5173'], allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
