import asyncio
from time import time

from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse

fixture = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@fixture.api_route("/{scenario}", methods=["GET", "HEAD"])
async def scenario(scenario: str):
    if scenario == "slow":
        await asyncio.sleep(2)
    elif scenario == "timeout":
        await asyncio.sleep(15)
    elif scenario == "invalid":
        return PlainTextResponse("invalid fixture JSON", media_type="application/json")
    status = {
        "not-found": 404,
        "error": 500,
        "unavailable": 503,
        "healthy": 200,
        "slow": 200,
        "timeout": 200,
        "recovered": 200,
        "cycle": 503 if int(time() // 60) % 8 in (2, 3, 4) else 200,
        "intermittent": 503 if int(time() // 60) % 2 else 200,
    }.get(scenario, 404)
    return JSONResponse({"ok": status == 200, "scenario": scenario}, status_code=status)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/_fixture", fixture)
