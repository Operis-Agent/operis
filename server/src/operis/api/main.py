from fastapi import FastAPI

from operis.api import investigations
from operis.api.common import add_error_handlers

app = FastAPI(title="Operis API")
add_error_handlers(app)
app.include_router(investigations.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
