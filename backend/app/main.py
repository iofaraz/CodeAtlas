
from fastapi import FastAPI

from .api.search import router as search_router

app = FastAPI(
    title="CodeAtlas API",
    description="Navigate the World of Technical Knowledge",
    version="1.0.0"
)
app.state.search_service = None
app.include_router(search_router)


@app.get("/")
def home():
    return {
        "message": "Welcome to CodeAtlas!",
        "status": "API is running"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
