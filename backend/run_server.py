"""
backend/run_server.py
CLI entrypoint to launch the FastAPI + WebSocket simulation backend.
"""

import argparse
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import uvicorn  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Autonomous Rail Dispatcher v2 Backend Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--day", default="mon", choices=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
    parser.add_argument("--model", default="hybrid_ai")
    parser.add_argument("--speed", type=float, default=5.0)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    os.environ["SIM_DAY"] = args.day
    os.environ["SIM_MODEL"] = args.model
    os.environ["SIM_SPEED"] = str(args.speed)

    uvicorn.run(
        "backend.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
