import os
import asyncio
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import Optional

app = FastAPI(title="Bug-SOAR Agent", version="1.0.0")

# Global state for tracking
agent_running = False


class AgentRunRequest(BaseModel):
    incident_id: str
    scoped_key: str
    max_turns: int = 15


class AgentRunResponse(BaseModel):
    success: bool
    message: str
    turns_used: int = 0


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {
        "status": "ok",
        "service": "bug-soar-agent",
    }


@app.post("/agent/run", response_model=AgentRunResponse)
async def run_agent(request: AgentRunRequest):
    """Trigger the SOAR agent for a specific incident with a scoped key."""
    global agent_running

    if agent_running:
        raise HTTPException(status_code=409, detail="Agent already running")

    if not request.scoped_key:
        return AgentRunResponse(
            success=False,
            message="scoped_key is required",
            turns_used=0
        )

    agent_running = True
    try:
        # Import and run the agent
        from agent.runner import BugSoarAgent
        agent = BugSoarAgent(request.scoped_key, request.incident_id, max_turns=request.max_turns)
        await agent.run()

        return AgentRunResponse(
            success=True,
            message=f"Agent completed for incident {request.incident_id}",
            turns_used=agent.turns_used
        )
    except Exception as e:
        return AgentRunResponse(
            success=False,
            message=f"Agent error: {str(e)}",
            turns_used=0
        )
    finally:
        agent_running = False


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8002)