"""Bug-SOAR Agent runner using key_gateway scoped keys."""
import os
import sys
import json
import asyncio
import httpx
from pathlib import Path
from typing import List, Dict, Any

# Agent Configuration
KEY_GATEWAY_URL = os.environ.get("KEY_GATEWAY_URL", "http://127.0.0.1:8003")
LLM_MODEL = os.environ.get("LLM_MODEL", "mistralai/mistral-large-4-1t-a52b")
MAX_TURNS = 15

SYSTEM_PROMPT = """You are a Bug-SOAR Autonomous Remediation Agent. Your goal is to investigate and fix 500 errors in the 'victim_app' service.

## OPERATING PROTOCOL:
1. **Context**: Receive incident ID and context via get_error_context.
2. **Investigation**:
   - Search past incidents for similar fingerprints using search_past_incidents.
   - Read source code files using read_source_file.
   - Run existing tests to see if any cover the failure using run_test_suite.
3. **Reproduce**: Create a minimal failing test case if possible (apply_safe_patch with is_test_file=true).
4. **Patch**:
   - Propose a precise patch using apply_safe_patch.
   - The patch MUST follow clean coding standards and preserve original functionality.
   - Policy will BLOCK patches to protected paths (payments/**, auth/**, config/**) or diffs > 25 lines.
5. **Verify**:
   - Run run_test_suite to ensure the patch works AND doesn't break regressions.
   - If tests fail, revert or fix.
6. **Commit & Verify**:
   - Use commit_reload_and_verify to commit, restart, and replay the failing request.
   - Auto-revert happens if replay fails.
7. **Update Incident**: Mark status (SOAK_VERIFIED, ESCALATED, etc.) with update_incident.

## CONSTRAINTS:
- Use ONLY the provided 7 MCP tools.
- NEVER delete files.
- If the endpoint is '/payments/charge', you are NOT allowed to patch it (PROTECTED).
- Stay within 15 turns.
- One tool call per turn maximum (except initial context gathering).
"""


class BugSoarAgent:
    def __init__(self, scoped_key: str, incident_id: str, max_turns: int = MAX_TURNS):
        self.scoped_key = scoped_key
        self.incident_id = incident_id
        self.max_turns = max_turns
        self.messages: List[Dict[str, Any]] = []
        self.turns = 0
        self.turns_used = 0
        self.mcp_tools: List[Dict[str, Any]] = []

    async def _call_gateway(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Call key_gateway /chat/completions endpoint."""
        payload = {
            "model": LLM_MODEL,
            "messages": messages,
            "tool_choice": "auto",
            "max_tokens": 4096,
        }
        if tools:
            payload["tools"] = tools

        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                f"{KEY_GATEWAY_URL}/gateway/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.scoped_key}",
                    "X-Task-Id": self.incident_id,
                    "Content-Type": "application/json",
                },
                json=payload
            )

            if resp.status_code >= 400:
                error_detail = resp.text
                try:
                    error_json = resp.json()
                    error_detail = error_json.get("detail", error_detail)
                except Exception:
                    pass
                raise Exception(f"Gateway error {resp.status_code}: {type(error_detail).__name__}: {repr(error_detail)}")

            return resp.json()

    async def _get_mcp_tools(self) -> List[Dict[str, Any]]:
        """Get MCP tool schemas and convert to OpenAI format."""
        if self.mcp_tools:
            return self.mcp_tools

        # Import MCP client here to get tool schemas
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        project_root = Path(__file__).parent.parent
        mcp_server_path = project_root / "mcp_server" / "server.py"

        env = os.environ.copy()
        env["PYTHONPATH"] = str(project_root)

        server_params = StdioServerParameters(
            command=sys.executable,
            args=[str(mcp_server_path)],
            env=env,
        )

        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_result = await session.list_tools()

                # Convert MCP tools to OpenAI function format
                openai_tools = []
                for t in tools_result.tools:
                    # MCP tool.inputSchema is already JSON Schema format
                    openai_tools.append({
                        "type": "function",
                        "function": {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.inputSchema
                        }
                    })

                # Sort deterministically by name
                openai_tools.sort(key=lambda x: x["function"]["name"])
                self.mcp_tools = openai_tools
                return self.mcp_tools

    async def _call_mcp_tool(self, tool_name: str, tool_input: Dict[str, Any]) -> str:
        """Call an MCP tool via the MCP server."""
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        project_root = Path(__file__).parent.parent
        mcp_server_path = project_root / "mcp_server" / "server.py"

        env = os.environ.copy()
        env["PYTHONPATH"] = str(project_root)

        server_params = StdioServerParameters(
            command=sys.executable,
            args=[str(mcp_server_path)],
            env=env,
        )

        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, tool_input)
                return str(result.content[0].text) if result.content else "No result"

    async def run(self):
        print(f"[*] Starting SOAR Agent for Incident {self.incident_id}")

        # Get MCP tools (convert to OpenAI format)
        tools = await self._get_mcp_tools()

        # Initial turn: get context via MCP
        initial_context = await self._call_mcp_tool("get_error_context", {"incident_id": self.incident_id})
        context_data = json.loads(initial_context) if initial_context else {}

        self.messages.append({
            "role": "user",
            "content": f"New Incident Detected: {self.incident_id}\nContext: {json.dumps(context_data, default=str)}"
        })

        while self.turns < self.max_turns:
            self.turns += 1
            self.turns_used = self.turns

            # Call key_gateway with current messages and tools
            try:
                response = await self._call_gateway(self.messages, tools)
            except Exception as e:
                print(f"[!] Gateway call failed: {e}")
                break

            # Process response
            choice = response["choices"][0]
            message = choice["message"]

            # Add assistant message to history
            assistant_msg = {
                "role": "assistant",
                "content": message.get("content"),
            }
            if message.get("tool_calls"):
                assistant_msg["tool_calls"] = message["tool_calls"]
            self.messages.append(assistant_msg)

            # Handle tool calls
            tool_calls = message.get("tool_calls", [])
            if not tool_calls:
                print(f"[*] Agent finished in {self.turns} turns.")
                break

            # Execute tool calls
            tool_results = []
            for tc in tool_calls:
                tool_name = tc["function"]["name"]
                tool_args = json.loads(tc["function"]["arguments"])
                tool_call_id = tc["id"]

                print(f"[*] Turn {self.turns}: Agent calling tool: {tool_name}")

                try:
                    result = await self._call_mcp_tool(tool_name, tool_args)
                    tool_results.append({
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "content": result
                    })
                except Exception as e:
                    tool_results.append({
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "content": f"Tool error: {str(e)}"
                    })

            # Add tool results to messages
            self.messages.extend(tool_results)

        # Ensure incident is updated with final status if not already
        if self.turns >= self.max_turns:
            print(f"[*] Max turns ({self.max_turns}) reached.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--incident-id", required=True)
    parser.add_argument("--scoped-key", required=True)
    parser.add_argument("--max-turns", type=int, default=MAX_TURNS)
    args = parser.parse_args()

    asyncio.run(BugSoarAgent(args.scoped_key, args.incident_id, args.max_turns).run())