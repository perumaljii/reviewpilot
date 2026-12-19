
from fastapi import FastAPI
from app.api.router import api_router

app = FastAPI(
    title="ReviewPilot API",
    description="AI-powered GitHub Pull Request Code Review",
    version="1.0.0",
)

app.include_router(api_router, prefix="/api")


#python -m uvicorn app.main:app --reload