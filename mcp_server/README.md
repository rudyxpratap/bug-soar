_id: mcp_server
description: MCP server with 7 tools for Bug-SOAR agent loop
---

# MCP Server Implementation
Creating `mcp_server/server.py` using FastMCP with 7 deterministic tools:
1. `list_files(directory)`
2. `read_file(file_path)`
3. `search_code(query, file_pattern)`
4. `run_pytest(test_path)`
5. `apply_git_patch(file_path, old_string, new_string)`
6. `search_past_incidents(query)`
7. `get_incident_context(incident_id)`
