from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.agent import router as agent_router
from app.auth import router as auth_router
from app.config import settings
from app.database import Base, engine
from app.mcp.server import mcp_asgi_app, mcp_lifespan
from app.routers.commerce import router as commerce_router
from app.services.order_simulator import order_status_simulator_loop


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    if settings.is_gemini_enabled():
        print(f"Genie Agent Mode: LLM mode (gemini - {settings.GEMINI_MODEL})")
    else:
        print("Genie Agent Mode: deterministic fallback mode (no live GEMINI_API_KEY configured)")
    stop_event = asyncio.Event()
    sim_task: asyncio.Task | None = None
    if settings.ENABLE_ORDER_SIMULATOR:
        sim_task = asyncio.create_task(order_status_simulator_loop(stop_event))
    try:
        async with mcp_lifespan():
            yield
    finally:
        stop_event.set()
        if sim_task is not None:
            await sim_task


app = FastAPI(title="Twiggy Commerce API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(commerce_router)
app.include_router(agent_router)
app.mount("/mcp", mcp_asgi_app)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
